import asyncio
import base64
import io
from typing import Optional

import pytest
from fastapi import BackgroundTasks, HTTPException
from PIL import Image
from starlette.requests import Request

import app.main as main_module
import app.hardware as hardware_module
import app.print_webhook_service as print_webhook_service
from app.config import ChannelConfig, ChannelModuleAssignment, ModuleInstance, PrintWebhookConfig
from app.modules import print_webhook


def _make_request(
    body: bytes,
    *,
    content_type: str,
    token: Optional[str] = None,
    extra_headers: Optional[dict[str, str]] = None,
) -> Request:
    headers = [(b"content-type", content_type.encode("latin-1"))]
    if token is not None:
        headers.append((b"authorization", f"Bearer {token}".encode("latin-1")))
    for key, value in (extra_headers or {}).items():
        headers.append((key.encode("latin-1"), value.encode("latin-1")))

    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/hook/front-door",
        "raw_path": b"/hook/front-door",
        "query_string": b"",
        "headers": headers,
        "client": ("127.0.0.1", 1234),
        "server": ("testserver", 80),
    }
    return Request(scope, receive)


def _print_module(
    module_id: str = "print-1",
    *,
    endpoint_path: str = "front-door",
    token: str = "secret-token",
    name: str = "Front Door",
    **config_overrides,
) -> ModuleInstance:
    config = {
        "token": token,
        "endpoint_path": endpoint_path,
        "accept_text": True,
        "accept_images": True,
        "accept_json": True,
        "max_image_height_dots": 96,
    }
    config.update(config_overrides)
    return ModuleInstance(
        id=module_id,
        type="print_webhook",
        name=name,
        config=config,
    )


class _RecordingPrinter:
    def __init__(self):
        self.headers = []
        self.captions = []
        self.lines = 0
        self.body = []
        self.images = []
        self.reset_calls = []
        self.flushed = 0
        self.blocks = []

    def print_header(self, text, icon=None, icon_size=24):  # noqa: ARG002
        self.headers.append(text)

    def print_block(self, render, space_after=0, text=""):  # noqa: ARG002
        render(384)
        self.blocks.append(text)

    def print_space(self, dots):  # noqa: ARG002
        return None

    def print_caption(self, text):
        self.captions.append(text)

    def print_line(self):
        self.lines += 1

    def print_body(self, text):
        self.body.append(text)

    def print_image(self, image):
        self.images.append(image.copy())

    def reset_buffer(self, max_lines=0):
        self.reset_calls.append(max_lines)

    def flush_buffer(self):
        self.flushed += 1


def _png_bytes(width: int = 16, height: int = 8) -> bytes:
    image = Image.new("RGB", (width, height), "black")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_load_embedded_image_data_uri_decodes_and_resizes_png():
    encoded = base64.b64encode(_png_bytes(width=16, height=8)).decode("ascii")

    image = print_webhook.load_embedded_image_data_uri(
        f"data:image/png;base64,{encoded}",
        max_height=4,
    )

    assert image.size == (8, 4)


def test_load_image_bytes_for_print_decodes_and_resizes_jpeg():
    image = Image.new("RGB", (16, 8), "black")
    output = io.BytesIO()
    image.save(output, format="JPEG")

    prepared = print_webhook.load_image_bytes_for_print(
        output.getvalue(),
        "image/jpeg",
        max_height=4,
    )

    assert prepared.size == (8, 4)


def test_load_image_bytes_for_print_rejects_excessive_dimensions(monkeypatch):
    monkeypatch.setattr(
        print_webhook,
        "INCOMING_WEBHOOK_EMBEDDED_IMAGE_MAX_PIXELS",
        100,
    )

    with pytest.raises(ValueError, match="dimensions are too large"):
        print_webhook.load_image_bytes_for_print(
            _png_bytes(width=16, height=8),
            "image/png",
        )


def test_load_image_bytes_for_print_rejects_excessive_bytes(monkeypatch):
    monkeypatch.setattr(
        print_webhook,
        "INCOMING_WEBHOOK_REMOTE_IMAGE_MAX_BYTES",
        8,
    )

    with pytest.raises(ValueError, match="too large"):
        print_webhook.load_image_bytes_for_print(
            _png_bytes(),
            "image/png",
        )


def test_load_embedded_image_data_uri_rejects_excessive_dimensions(monkeypatch):
    encoded = base64.b64encode(_png_bytes(width=16, height=8)).decode("ascii")
    monkeypatch.setattr(
        print_webhook,
        "INCOMING_WEBHOOK_EMBEDDED_IMAGE_MAX_PIXELS",
        100,
    )

    with pytest.raises(ValueError, match="dimensions are too large"):
        print_webhook.load_embedded_image_data_uri(
            f"data:image/png;base64,{encoded}"
        )


@pytest.mark.parametrize(
    ("data_uri", "message"),
    [
        ("https://example.test/image.png", "Only embedded"),
        ("data:image/png;base64,not-base64", "not valid base64"),
        ("data:image/jpeg;base64," + base64.b64encode(_png_bytes()).decode(), "does not match"),
    ],
)
def test_load_embedded_image_data_uri_rejects_unsupported_data(data_uri, message):
    with pytest.raises(ValueError, match=message):
        print_webhook.load_embedded_image_data_uri(data_uri)


def test_print_webhook_module_type_is_registered():
    result = asyncio.run(main_module.get_module_types())

    assert any(
        module_type["id"] == "print_webhook"
        for module_type in result["moduleTypes"]
    )


def test_normalize_print_webhook_generates_token_when_requested(monkeypatch):
    module = _print_module(token="", endpoint_path="")
    monkeypatch.setattr(
        print_webhook_service,
        "generate_token",
        lambda: "generated-token-123",
    )

    print_webhook_service.normalize_module_config(
        {},
        module,
        generate_token_if_missing=True,
    )

    assert module.config["token"] == "generated-token-123"
    assert module.config["endpoint_path"] == "front-door"


def test_normalize_print_webhook_allows_blank_token_when_not_generating():
    module = _print_module(token="", endpoint_path="")

    print_webhook_service.normalize_module_config({}, module)

    assert module.config["token"] == ""
    assert module.config["endpoint_path"] == "front-door"


def test_normalize_print_webhook_generates_unique_endpoint_path_when_needed():
    existing = _print_module(
        module_id="existing-print",
        endpoint_path="print-endpoint",
        name="Print Endpoint",
    )
    module = _print_module(
        module_id="new-print",
        endpoint_path="",
        token="",
        name="Print Endpoint",
    )

    print_webhook_service.normalize_module_config(
        {existing.id: existing},
        module,
        generate_token_if_missing=True,
    )

    assert module.config["endpoint_path"] == "print-endpoint-2"
    assert module.config["token"] != ""


def test_receive_print_webhook_returns_404_for_unknown_endpoint(monkeypatch):
    monkeypatch.setattr(main_module.settings, "modules", {})

    request = _make_request(b"hello", content_type="text/plain", token="secret")
    background_tasks = BackgroundTasks()

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(
            main_module.receive_print_webhook("missing", request, background_tasks)
        )

    assert excinfo.value.status_code == 404


def test_receive_print_webhook_requires_valid_bearer_token(monkeypatch):
    module = _print_module()
    monkeypatch.setattr(main_module.settings, "modules", {module.id: module})

    request = _make_request(b"hello", content_type="text/plain", token="wrong")
    background_tasks = BackgroundTasks()

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(
            main_module.receive_print_webhook("front-door", request, background_tasks)
        )

    assert excinfo.value.status_code == 401


def test_receive_print_webhook_allows_missing_auth_when_token_blank(monkeypatch):
    module = _print_module(token="")
    monkeypatch.setattr(main_module.settings, "modules", {module.id: module})
    monkeypatch.setattr(
        main_module.settings,
        "channels",
        {1: ChannelConfig(modules=[ChannelModuleAssignment(module_id=module.id, order=0)])},
    )
    monkeypatch.setattr(main_module.dial, "read_position", lambda: 1)
    monkeypatch.setattr(main_module, "try_begin_print_job", lambda debounce=False: True)

    request = _make_request(b"hello", content_type="text/plain", token=None)
    background_tasks = BackgroundTasks()

    response = asyncio.run(
        main_module.receive_print_webhook("front-door", request, background_tasks)
    )

    assert response.status_code == 202
    assert len(background_tasks.tasks) == 1


def test_receive_print_webhook_requires_active_channel(monkeypatch):
    module = _print_module()
    monkeypatch.setattr(main_module.settings, "modules", {module.id: module})
    monkeypatch.setattr(
        main_module.settings,
        "channels",
        {2: ChannelConfig(modules=[ChannelModuleAssignment(module_id=module.id, order=0)])},
    )
    monkeypatch.setattr(main_module.dial, "read_position", lambda: 1)

    request = _make_request(
        b"hello",
        content_type="text/plain",
        token=module.config["token"],
    )
    background_tasks = BackgroundTasks()

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(
            main_module.receive_print_webhook("front-door", request, background_tasks)
        )

    assert excinfo.value.status_code == 503


def test_receive_print_webhook_can_print_when_channel_inactive(monkeypatch):
    module = _print_module(print_when_channel_active=False)
    monkeypatch.setattr(main_module.settings, "modules", {module.id: module})
    monkeypatch.setattr(
        main_module.settings,
        "channels",
        {2: ChannelConfig(modules=[ChannelModuleAssignment(module_id=module.id, order=0)])},
    )
    monkeypatch.setattr(main_module.dial, "read_position", lambda: 1)
    monkeypatch.setattr(main_module, "try_begin_print_job", lambda debounce=False: True)

    request = _make_request(
        b"hello",
        content_type="text/plain",
        token=module.config["token"],
    )
    background_tasks = BackgroundTasks()

    response = asyncio.run(
        main_module.receive_print_webhook("front-door", request, background_tasks)
    )

    assert response.status_code == 202
    assert len(background_tasks.tasks) == 1


def test_receive_print_webhook_returns_423_when_printer_busy(monkeypatch):
    module = _print_module()
    monkeypatch.setattr(main_module.settings, "modules", {module.id: module})
    monkeypatch.setattr(
        main_module.settings,
        "channels",
        {1: ChannelConfig(modules=[ChannelModuleAssignment(module_id=module.id, order=0)])},
    )
    monkeypatch.setattr(main_module.dial, "read_position", lambda: 1)
    monkeypatch.setattr(main_module, "try_begin_print_job", lambda debounce=False: False)

    request = _make_request(
        b"hello",
        content_type="text/plain",
        token=module.config["token"],
    )
    background_tasks = BackgroundTasks()

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(
            main_module.receive_print_webhook("front-door", request, background_tasks)
        )

    assert excinfo.value.status_code == 423


def test_receive_print_webhook_accepts_text_and_schedules_background_print(
    monkeypatch,
):
    module = _print_module()
    monkeypatch.setattr(main_module.settings, "modules", {module.id: module})
    monkeypatch.setattr(
        main_module.settings,
        "channels",
        {1: ChannelConfig(modules=[ChannelModuleAssignment(module_id=module.id, order=0)])},
    )
    monkeypatch.setattr(main_module.dial, "read_position", lambda: 1)
    monkeypatch.setattr(main_module, "try_begin_print_job", lambda debounce=False: True)

    request = _make_request(
        b"Front door motion",
        content_type="text/plain; charset=utf-8",
        token=module.config["token"],
    )
    background_tasks = BackgroundTasks()

    response = asyncio.run(
        main_module.receive_print_webhook("front-door", request, background_tasks)
    )

    assert response.status_code == 202
    assert len(background_tasks.tasks) == 1


def test_receive_print_webhook_rejects_oversized_body_before_reading_entire_payload(
    monkeypatch,
):
    module = _print_module()
    monkeypatch.setattr(main_module.settings, "modules", {module.id: module})
    monkeypatch.setattr(
        main_module.settings,
        "channels",
        {1: ChannelConfig(modules=[ChannelModuleAssignment(module_id=module.id, order=0)])},
    )
    monkeypatch.setattr(main_module.dial, "read_position", lambda: 1)
    monkeypatch.setattr(print_webhook, "INCOMING_WEBHOOK_MAX_REQUEST_BYTES", 4)

    request = _make_request(
        b"hello",
        content_type="text/plain",
        token=module.config["token"],
        extra_headers={"content-length": "5"},
    )
    background_tasks = BackgroundTasks()

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(
            main_module.receive_print_webhook("front-door", request, background_tasks)
        )

    assert excinfo.value.status_code == 413
    assert "Request body too large" in excinfo.value.detail


def test_receive_print_webhook_rejects_unknown_json_item_type(monkeypatch):
    module = _print_module()
    monkeypatch.setattr(main_module.settings, "modules", {module.id: module})
    monkeypatch.setattr(
        main_module.settings,
        "channels",
        {1: ChannelConfig(modules=[ChannelModuleAssignment(module_id=module.id, order=0)])},
    )
    monkeypatch.setattr(main_module.dial, "read_position", lambda: 1)

    body = (
        b'{"title":"Door","items":[{"type":"video","url":"https://example.test/clip.mp4"}]}'
    )
    request = _make_request(
        body,
        content_type="application/json",
        token=module.config["token"],
    )
    background_tasks = BackgroundTasks()

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(
            main_module.receive_print_webhook("front-door", request, background_tasks)
        )

    assert excinfo.value.status_code == 400
    assert "Unsupported print item type" in excinfo.value.detail


def test_receive_print_webhook_rejects_svg_with_clear_error(monkeypatch):
    module = _print_module()
    monkeypatch.setattr(main_module.settings, "modules", {module.id: module})
    monkeypatch.setattr(
        main_module.settings,
        "channels",
        {1: ChannelConfig(modules=[ChannelModuleAssignment(module_id=module.id, order=0)])},
    )
    monkeypatch.setattr(main_module.dial, "read_position", lambda: 1)

    request = _make_request(
        b"<svg xmlns='http://www.w3.org/2000/svg'></svg>",
        content_type="image/svg+xml",
        token=module.config["token"],
    )
    background_tasks = BackgroundTasks()

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(
            main_module.receive_print_webhook("front-door", request, background_tasks)
        )

    assert excinfo.value.status_code == 400
    assert "SVG is not supported" in excinfo.value.detail


def test_parse_request_payload_rejects_invalid_raster_bytes():
    module_config = PrintWebhookConfig(token="secret", endpoint_path="front-door")

    with pytest.raises(ValueError) as excinfo:
        print_webhook.parse_request_payload(
            content_type="image/png",
            body=b"not really an image",
            config=module_config,
            module_name="Front Door",
        )

    assert "Unsupported or invalid image" in str(excinfo.value)


def test_parse_request_payload_for_json_print_job_decodes_image_data():
    module_config = PrintWebhookConfig(token="secret", endpoint_path="front-door")
    image_data = print_webhook.base64.b64encode(_png_bytes()).decode("ascii")
    body = (
        '{"title":"Door","subtitle":"Motion","items":['
        '{"type":"text","text":"Someone is here."},'
        f'{{"type":"image_data","data":"{image_data}"}}'
        "]}".encode("utf-8")
    )

    job = print_webhook.parse_request_payload(
        content_type="application/vnd.pc1.print+json",
        body=body,
        config=module_config,
        module_name="Front Door",
    )

    assert job["job_type"] == "json"
    assert job["title"] == "Door"
    assert job["subtitle"] == "Motion"
    assert job["items"][0]["type"] == "text"
    assert job["items"][1]["type"] == "image_data"
    assert isinstance(job["items"][1]["image_bytes"], bytes)


def test_parse_request_payload_rejects_private_image_url():
    module_config = PrintWebhookConfig(token="secret", endpoint_path="front-door")
    body = (
        b'{"title":"Door","items":['
        b'{"type":"image_url","url":"http://127.0.0.1/snapshot.png"}'
        b"]}"
    )

    with pytest.raises(ValueError) as excinfo:
        print_webhook.parse_request_payload(
            content_type="application/json",
            body=body,
            config=module_config,
            module_name="Front Door",
        )

    assert "public host" in str(excinfo.value)


def test_parse_request_payload_uses_module_name_when_json_title_missing():
    module_config = PrintWebhookConfig(
        token="secret",
        endpoint_path="front-door",
        print_header="Legacy Header",
    )
    body = b'{"subtitle":"Motion","items":[{"type":"text","text":"Someone is here."}]}'

    job = print_webhook.parse_request_payload(
        content_type="application/json",
        body=body,
        config=module_config,
        module_name="Front Door",
    )

    assert job["title"] == "Front Door"


def test_parse_request_payload_preserves_explicit_null_json_title():
    module_config = PrintWebhookConfig(
        token="secret",
        endpoint_path="front-door",
    )
    body = b'{"title":null,"subtitle":"Motion","items":[{"type":"text","text":"Someone is here."}]}'

    job = print_webhook.parse_request_payload(
        content_type="application/json",
        body=body,
        config=module_config,
        module_name="Front Door",
    )

    assert "title" in job
    assert job["title"] is None


def test_parse_request_payload_text_uses_module_name_over_legacy_header():
    module_config = PrintWebhookConfig(
        token="secret",
        endpoint_path="front-door",
        print_header="Legacy Header",
    )

    job = print_webhook.parse_request_payload(
        content_type="text/plain",
        body=b"Motion detected",
        config=module_config,
        module_name="Front Door",
    )

    assert job["title"] == "Front Door"


def test_print_parsed_job_prints_text_and_remote_image(monkeypatch):
    printer = _RecordingPrinter()
    module_config = PrintWebhookConfig(
        token="secret",
        endpoint_path="front-door",
        max_image_height_dots=64,
    )
    requested = {}

    class _ImageResponse:
        status_code = 200
        headers = {"content-length": str(len(_png_bytes(width=100, height=128)))}

        def raise_for_status(self):
            return None

        def iter_content(self, chunk_size=65536):  # noqa: ARG002
            yield _png_bytes(width=100, height=128)

        def close(self):
            return None

    def fake_get(url, timeout=10, stream=True, allow_redirects=False):  # noqa: ARG001
        requested["url"] = url
        return _ImageResponse()

    monkeypatch.setattr(print_webhook, "validate_remote_image_url", lambda url: url)
    monkeypatch.setattr(print_webhook.requests, "get", fake_get)

    print_webhook.print_parsed_job(
        printer,
        {
            "job_type": "json",
            "title": "Front Door",
            "subtitle": "Motion detected",
            "items": [
                {"type": "text", "text": "Someone is at the door."},
                {"type": "image_url", "url": "https://example.test/snapshot.png"},
            ],
        },
        module_config,
        "Print Webhook",
    )

    assert printer.blocks[0].startswith("PRINT WEBHOOK\n")  # the module's top
    assert "Front Door" in printer.blocks  # the job's title, as a headline
    assert "Motion detected" in printer.captions
    assert printer.body == ["Someone is at the door."]
    assert requested["url"] == "https://example.test/snapshot.png"
    assert len(printer.images) == 1
    assert printer.images[0].size == (50, 64)


def test_print_parsed_job_prints_error_when_remote_image_exceeds_limit(monkeypatch):
    printer = _RecordingPrinter()
    module_config = PrintWebhookConfig(
        token="secret",
        endpoint_path="front-door",
        max_image_height_dots=64,
    )

    class _ImageResponse:
        status_code = 200
        headers = {"content-length": "10"}

        def raise_for_status(self):
            return None

        def iter_content(self, chunk_size=65536):  # noqa: ARG002
            yield b"12345"
            yield b"67890"

        def close(self):
            return None

    monkeypatch.setattr(print_webhook, "INCOMING_WEBHOOK_REMOTE_IMAGE_MAX_BYTES", 8)
    monkeypatch.setattr(print_webhook, "validate_remote_image_url", lambda url: url)
    monkeypatch.setattr(
        print_webhook.requests,
        "get",
        lambda url, timeout=10, stream=True, allow_redirects=False: _ImageResponse(),  # noqa: ARG005
    )

    print_webhook.print_parsed_job(
        printer,
        {
            "job_type": "json",
            "title": "Front Door",
            "items": [
                {"type": "image_url", "url": "https://example.test/snapshot.png"},
            ],
        },
        module_config,
        "Print Webhook",
    )

    assert printer.images == []
    assert printer.body == []
    assert any(block.startswith("Couldn't fetch a picture.") for block in printer.blocks)


def test_print_parsed_job_prints_request_metadata_lines():
    printer = _RecordingPrinter()
    module_config = PrintWebhookConfig(
        token="secret",
        endpoint_path="front-door",
        print_sender_ip=True,
        print_content_type=True,
        print_user_agent=True,
    )

    print_webhook.print_parsed_job(
        printer,
        {
            "job_type": "text",
            "title": "Front Door",
            "text": "Motion detected",
            "metadata_lines": [
                "From: 127.0.0.1",
                "Type: application/json",
                "UA: curl/8.7.1",
            ],
        },
        module_config,
        "Print Webhook",
    )

    assert "From: 127.0.0.1" in printer.captions
    assert "Type: application/json" in printer.captions
    assert "UA: curl/8.7.1" in printer.captions


def test_print_parsed_job_skips_start_block_when_title_is_none():
    printer = _RecordingPrinter()
    module_config = PrintWebhookConfig(
        token="secret",
        endpoint_path="front-door",
    )

    print_webhook.print_parsed_job(
        printer,
        {
            "job_type": "json",
            "title": None,
            "subtitle": None,
            "items": [{"type": "text", "text": "Someone is at the door."}],
            "metadata_lines": ["From: 127.0.0.1"],
        },
        module_config,
        "Print Webhook",
    )

    assert printer.headers == []
    assert printer.lines == 0
    assert printer.captions == []
    assert printer.body == ["Someone is at the door."]


def test_build_print_webhook_metadata_lines_respects_config():
    request = _make_request(
        b"hello",
        content_type="text/plain; charset=utf-8",
        token=None,
    )
    request.scope["headers"].append((b"user-agent", b"curl/8.7.1"))
    config = PrintWebhookConfig(
        endpoint_path="front-door",
        print_sender_ip=True,
        print_content_type=True,
        print_user_agent=True,
    )

    lines = print_webhook_service.build_metadata_lines(request, config)

    assert lines == [
        "From: 127.0.0.1",
        "Type: text/plain",
        "UA: curl/8.7.1",
    ]


def test_format_print_webhook_receipt_reflects_auth_mode():
    printer = _RecordingPrinter()

    print_webhook.format_print_webhook_receipt(
        printer,
        config={"endpoint_path": "front-door", "token": "secret-token"},
        module_name="Front Door",
        module_id="print-1",
    )
    print_webhook.format_print_webhook_receipt(
        printer,
        config={"endpoint_path": "front-door", "token": ""},
        module_name="Front Door",
        module_id="print-1",
    )

    assert "Token secret-token" in printer.blocks
    assert "Token Off" in printer.blocks


def test_run_print_webhook_print_job_clears_reservation(monkeypatch):
    module = _print_module()
    printer = _RecordingPrinter()
    cleared = []

    monkeypatch.setattr(main_module.settings, "modules", {module.id: module})
    monkeypatch.setattr(main_module.settings, "max_print_lines", 200)
    monkeypatch.setattr(main_module, "printer", printer)
    monkeypatch.setattr(
        main_module,
        "clear_print_reservation",
        lambda clear_hold=False: cleared.append(clear_hold),
    )

    asyncio.run(
        main_module._run_print_webhook_print_job(
            module.id,
            {
                "job_type": "text",
                "title": "Front Door",
                "text": "Motion detected",
            },
        )
    )

    assert printer.reset_calls == [200]
    assert printer.blocks[0].startswith(module.name.upper() + "\n")
    assert printer.body == ["Motion detected"]
    assert printer.flushed == 1
    assert cleared == [False]


def test_api_printer_status_reports_reservation_busy(monkeypatch):
    monkeypatch.setattr(main_module, "_printer_is_available", lambda: True)
    monkeypatch.setattr(hardware_module, "print_in_progress", True)
    monkeypatch.setattr(hardware_module, "hold_action_in_progress", False)

    status = asyncio.run(main_module.get_printer_status())

    assert status["ready"] is False
    assert status["reason"] == "printing"


def test_api_printer_status_does_not_probe_hardware(monkeypatch):
    class _BusyPrinter:
        def is_printer_busy(self):
            pytest.fail("Status polling must not query the serial printer")

    monkeypatch.setattr(main_module, "printer", _BusyPrinter())
    monkeypatch.setattr(main_module, "_printer_is_available", lambda: True)
    monkeypatch.setattr(hardware_module, "print_in_progress", False)
    monkeypatch.setattr(hardware_module, "hold_action_in_progress", False)

    status = asyncio.run(main_module.get_printer_status())

    assert status["ready"] is True
    assert status["reason"] == "idle"


def test_api_printer_status_reports_idle_and_accepting_jobs(monkeypatch):
    class _IdlePrinter:
        def is_printer_busy(self):
            return False

    monkeypatch.setattr(main_module, "printer", _IdlePrinter())
    monkeypatch.setattr(main_module, "_printer_is_available", lambda: True)
    monkeypatch.setattr(hardware_module, "print_in_progress", False)
    monkeypatch.setattr(hardware_module, "hold_action_in_progress", False)

    status = asyncio.run(main_module.get_printer_status())

    assert status["ready"] is True
    assert status["reason"] == "idle"


def test_receive_print_webhook_returns_503_when_paper_out_is_cached(monkeypatch):
    from types import SimpleNamespace

    module = _print_module()
    monkeypatch.setattr(main_module.settings, "modules", {module.id: module})
    monkeypatch.setattr(
        main_module.settings,
        "channels",
        {1: ChannelConfig(modules=[ChannelModuleAssignment(module_id=module.id, order=0)])},
    )
    monkeypatch.setattr(main_module.dial, "read_position", lambda: 1)
    monkeypatch.setattr(main_module, "printer", SimpleNamespace(paper_out=True))
    reserved = []
    monkeypatch.setattr(
        main_module, "try_begin_print_job", lambda debounce=False: reserved.append(1) or True
    )

    request = _make_request(b"hello", content_type="text/plain", token=module.config["token"])

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(main_module.receive_print_webhook("front-door", request, BackgroundTasks()))

    # A job accepted with 202 would fail later where the client can't see it.
    assert excinfo.value.status_code == 503
    assert "paper" in excinfo.value.detail
    assert reserved == []


@pytest.mark.parametrize(
    "error,level,message",
    [
        ("paper", "WARNING", "out of paper"),
        ("other", "ERROR", "Print Endpoint job failed"),
    ],
)
def test_background_webhook_job_failure_is_logged_not_raised(
    monkeypatch, caplog, error, level, message
):
    from app.drivers.printer_serial import PrinterPaperOutError

    def failing_print(module_id, job):
        if error == "paper":
            raise PrinterPaperOutError("Printer is out of paper")
        raise RuntimeError("printer exploded")

    released = []
    monkeypatch.setattr(main_module, "_print_print_webhook_job_sync", failing_print)
    monkeypatch.setattr(
        main_module, "clear_print_reservation", lambda clear_hold=False: released.append(clear_hold)
    )

    with caplog.at_level("WARNING", logger="app.main"):
        # Raising here would surface as "Exception in ASGI application".
        asyncio.run(main_module._run_print_webhook_print_job("print-1", {}))

    assert released == [False]
    record = next(r for r in caplog.records if message in r.getMessage())
    assert record.levelname == level
    assert (record.exc_info is not None) is (error == "other")


@pytest.mark.parametrize("mode", ["RGBA", "LA", "P"])
def test_prepare_image_for_print_puts_transparency_on_white(mode):
    # A transparent pixel that stores black must print as white paper.
    if mode == "P":
        image = Image.new("P", (4, 4), 0)
        image.putpalette([0, 0, 0] * 256)
        image.info["transparency"] = 0
    else:
        image = Image.new(mode, (4, 4), (0, 0) if mode == "LA" else (0, 0, 0, 0))

    prepared = print_webhook.prepare_image_for_print(image)

    assert prepared.convert("L").getpixel((0, 0)) == 255
