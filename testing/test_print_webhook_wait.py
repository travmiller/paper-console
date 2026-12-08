"""Print Endpoint ?wait=true: the reply reports how the receipt ended."""

import asyncio
import threading

import pytest
from fastapi import BackgroundTasks
from starlette.requests import Request

import app.main as main_module
import app.print_webhook_service as print_webhook_service
from app.config import ChannelConfig, ChannelModuleAssignment
from app.drivers.printer_serial import PrinterPaperOutError

from test_print_webhook import _print_module, _RecordingPrinter


def _request(body: bytes, *, query: bytes = b"wait=true", token: str = "secret-token") -> Request:
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/hook/front-door",
            "raw_path": b"/hook/front-door",
            "query_string": query,
            "headers": [
                (b"content-type", b"text/plain"),
                (b"authorization", f"Bearer {token}".encode()),
            ],
            "client": ("127.0.0.1", 1234),
            "server": ("testserver", 80),
        },
        receive,
    )


class _StatsPrinter(_RecordingPrinter):
    """Recording printer that reports transport stats like the real driver."""

    def __init__(self, *, height=640, cancelled=False, error=None):
        super().__init__()
        self.last_transport_stats = {}
        self._height = height
        self._cancelled = cancelled
        self._error = error
        self.paper_out = False

    def flush_buffer(self):
        super().flush_buffer()
        if self._error is not None:
            raise self._error
        self.last_transport_stats = {"height": self._height, "cancelled": self._cancelled}

    def is_cancel_requested(self):
        return False


@pytest.fixture
def endpoint(monkeypatch):
    module = _print_module()
    monkeypatch.setattr(main_module.settings, "modules", {module.id: module})
    monkeypatch.setattr(main_module.settings, "max_print_lines", 200)
    monkeypatch.setattr(
        main_module.settings,
        "channels",
        {1: ChannelConfig(modules=[ChannelModuleAssignment(module_id=module.id, order=0)])},
    )
    monkeypatch.setattr(main_module.dial, "read_position", lambda: 1)
    monkeypatch.setattr(main_module, "try_begin_print_job", lambda debounce=False: True)
    released = []
    monkeypatch.setattr(
        main_module, "clear_print_reservation", lambda clear_hold=False: released.append(clear_hold)
    )
    return released


def _post(body=b"hello", **kwargs):
    background_tasks = BackgroundTasks()
    response = asyncio.run(
        main_module.receive_print_webhook("front-door", _request(body, **kwargs), background_tasks)
    )
    return response, background_tasks


def _json(response):
    import json

    return json.loads(response.body)


def test_wait_reports_printed_with_paper_length(monkeypatch, endpoint):
    monkeypatch.setattr(main_module, "printer", _StatsPrinter(height=640))

    response, background_tasks = _post()

    assert response.status_code == 200
    body = _json(response)
    assert body["status"] == "printed"
    assert body["rows"] == 640
    assert body["length_mm"] == 80
    assert "seconds" in body
    assert background_tasks.tasks == []
    assert endpoint == [False]


@pytest.mark.parametrize(
    "printer_kwargs,status_code,expected",
    [
        ({"cancelled": True}, 409, {"status": "cancelled"}),
        (
            {"error": PrinterPaperOutError("Printer ran out of paper during the receipt", bytes_written=900)},
            503,
            {"status": "paper_out", "partial": True},
        ),
        (
            {"error": PrinterPaperOutError("Printer is out of paper")},
            503,
            {"status": "paper_out", "partial": False},
        ),
        ({"error": RuntimeError("printer exploded")}, 500, {"status": "error", "detail": "printer exploded"}),
    ],
)
def test_wait_reports_how_the_receipt_ended(monkeypatch, endpoint, printer_kwargs, status_code, expected):
    monkeypatch.setattr(main_module, "printer", _StatsPrinter(**printer_kwargs))

    response, _ = _post()

    assert response.status_code == status_code
    body = _json(response)
    for key, value in expected.items():
        assert body[key] == value
    assert endpoint == [False]


def test_wait_returns_202_when_the_receipt_outlasts_the_limit(monkeypatch, endpoint):
    gate = threading.Event()

    def slow_print(module_id, job):
        gate.wait(5)
        return {"status": "printed"}

    monkeypatch.setattr(main_module, "_print_print_webhook_job_sync", slow_print)
    monkeypatch.setattr(main_module, "printer", _StatsPrinter())
    monkeypatch.setattr(main_module, "PRINT_WEBHOOK_WAIT_SECONDS", 0.05)

    async def scenario():
        response = await main_module.receive_print_webhook(
            "front-door", _request(b"hello"), BackgroundTasks()
        )
        assert endpoint == []  # still printing, still reserved
        gate.set()
        # The detached job finishes on its own and releases the printer.
        await asyncio.gather(*list(main_module._print_webhook_wait_tasks))
        return response

    response = asyncio.run(scenario())

    assert response.status_code == 202
    assert _json(response)["status"] == "printing"
    assert endpoint == [False]


def test_without_wait_the_reply_is_still_202_and_printing_runs_later(monkeypatch, endpoint):
    monkeypatch.setattr(main_module, "printer", _StatsPrinter())

    response, background_tasks = _post(query=b"")

    assert response.status_code == 202
    assert len(background_tasks.tasks) == 1
    assert endpoint == []


def test_print_job_reports_a_cancel_requested_during_the_receipt():
    module = _print_module()

    class _CancelledPrinter(_StatsPrinter):
        def is_cancel_requested(self):
            return True

    result = print_webhook_service.print_job(
        modules={module.id: module},
        printer=_CancelledPrinter(height=96),
        max_print_lines=200,
        module_id=module.id,
        job={"job_type": "text", "title": "Front Door", "text": "hi"},
    )

    # The receipt's full length would overstate what reached the paper.
    assert result == {"status": "cancelled"}
