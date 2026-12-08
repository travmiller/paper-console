"""Printer status must remain a passive snapshot during physical printing."""

import asyncio
import json
import threading
import time

import pytest
from PIL import Image

import app.hardware as hardware
import app.main as main
from testing.test_printer_transport import _FakeSerial, _make_driver


@pytest.fixture(autouse=True)
def idle_printer(monkeypatch):
    monkeypatch.setattr(hardware, "print_in_progress", False)
    monkeypatch.setattr(hardware, "hold_action_in_progress", False)
    monkeypatch.setattr(hardware, "hold_action_started_at", 0.0)
    monkeypatch.setattr(hardware, "printer_uart_reboot_pending", False)


@pytest.mark.parametrize(
    "printing,holding,available,reason",
    [
        (False, False, True, "idle"),
        (True, False, True, "printing"),
        (False, True, True, "hold"),
        (True, True, True, "printing"),
        (False, False, False, "unavailable"),
        (True, False, False, "unavailable"),
    ],
)
def test_status_uses_shared_reservation_state(
    monkeypatch, printing, holding, available, reason
):
    monkeypatch.setattr(main, "_printer_is_available", lambda: available)
    monkeypatch.setattr(hardware, "print_in_progress", printing)
    monkeypatch.setattr(hardware, "hold_action_in_progress", holding)
    monkeypatch.setattr(hardware, "hold_action_started_at", time.time())
    assert main._read_printer_status() == {"ready": reason == "idle", "reason": reason}


def test_stale_hold_expires_using_job_reservation_rules(monkeypatch):
    monkeypatch.setattr(main, "_printer_is_available", lambda: True)
    monkeypatch.setattr(hardware, "hold_action_in_progress", True)
    monkeypatch.setattr(
        hardware, "hold_action_started_at",
        time.time() - hardware.HOLD_ACTION_TIMEOUT_SECONDS - 1,
    )
    assert main._read_printer_status() == {"ready": True, "reason": "idle"}
    assert hardware.hold_action_in_progress is False


def test_uart_reboot_pending_is_unavailable_even_with_mock_fallback(monkeypatch):
    monkeypatch.setattr(main, "_printer_is_available", lambda: True)
    monkeypatch.setattr(hardware, "printer_uart_reboot_pending", True)
    assert main._read_printer_status() == {"ready": False, "reason": "unavailable"}


def test_driver_availability_failure_is_unavailable(monkeypatch):
    class BrokenPrinter:
        def is_available(self):
            raise OSError("serial disconnected")

    monkeypatch.setattr(main, "printer", BrokenPrinter())
    assert main._read_printer_status() == {"ready": False, "reason": "unavailable"}


def test_status_is_public_and_sends_no_serial_commands(monkeypatch):
    serial = _FakeSerial()
    driver = _make_driver(serial)
    monkeypatch.setattr(main, "printer", driver)

    async def scenario():
        messages = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            messages.append(message)

        await main.app(
            {
                "type": "http", "asgi": {"version": "3.0"},
                "http_version": "1.1", "method": "GET", "scheme": "http",
                "path": "/api/printer/status", "query_string": b"", "headers": [],
                "client": ("127.0.0.1", 12345), "server": ("pc-1.local", 80),
            },
            receive, send,
        )
        assert messages[0]["status"] == 200
        body = b"".join(m.get("body", b"") for m in messages[1:])
        assert json.loads(body) == {"ready": True, "reason": "idle"}

    asyncio.run(scenario())
    assert serial.written == b""


def test_status_during_flush_does_not_prevent_remote_cancellation(monkeypatch):
    serial = _FakeSerial()
    driver = _make_driver(serial)
    driver.print_buffer = [("text", "status regression receipt")]
    driver.max_lines = 0
    driver._max_lines_hit = False
    driver.cutter_feed_dots = 0
    driver._render_unified_bitmap = lambda ops: Image.new("1", (384, 24), 1)
    driver.wait_for_idle = lambda: None
    driver.check_paper = lambda: "ok"  # the paper query is covered elsewhere
    transmitting = threading.Event()
    cancelled_during_transport = []

    def transport(image):
        transmitting.set()
        # The real flush_buffer holds its I/O lock until transport returns.
        cancelled = driver._cancel_event.wait(timeout=2)
        cancelled_during_transport.append(cancelled)
        return {"cancelled": cancelled}

    driver._send_bitmap = transport
    monkeypatch.setattr(main, "printer", driver)
    monkeypatch.setattr(hardware, "printer", driver)
    monkeypatch.setattr(hardware, "print_in_progress", True)

    async def scenario():
        worker = threading.Thread(target=driver.flush_buffer)
        worker.start()
        try:
            assert transmitting.wait(timeout=2)
            assert await main.get_printer_status() == {"ready": False, "reason": "printing"}
            await main.debug_cancel_print()
            # Cancellation is a request; the job stays reserved until cleanup.
            assert await main.get_printer_status() == {"ready": False, "reason": "printing"}
        finally:
            driver.request_cancel()
            worker.join(timeout=3)
        assert not worker.is_alive()
        assert cancelled_during_transport == [True]
        hardware.clear_print_reservation(clear_hold=False)
        assert await main.get_printer_status() == {"ready": True, "reason": "idle"}

    asyncio.run(scenario())
    assert serial.written == b""


def test_cached_paper_out_is_reported_without_printer_io(monkeypatch):
    serial = _FakeSerial()
    driver = _make_driver(serial)
    driver.paper_out = True
    monkeypatch.setattr(main, "printer", driver)
    monkeypatch.setattr(hardware, "printer", driver)

    assert main._read_printer_status() == {"ready": False, "reason": "paper_out"}
    assert serial.written == b""

    monkeypatch.setattr(hardware, "print_in_progress", True)
    assert main._read_printer_status() == {"ready": False, "reason": "printing"}


def test_transport_worker_runs_upkeep_off_loop_and_skips_during_jobs(monkeypatch):
    calls = []
    loop_threads = []

    class Driver:
        def maintain_transport(self):
            calls.append(threading.current_thread() is not loop_threads[0])

    monkeypatch.setattr(main, "printer", Driver())
    monkeypatch.setattr(main, "PRINTER_TRANSPORT_CHECK_SECONDS", 0)
    monkeypatch.setattr(hardware, "shutting_down", False)

    async def scenario():
        loop_threads.append(threading.current_thread())
        monkeypatch.setattr(hardware, "print_in_progress", True)
        task = asyncio.create_task(main.printer_transport_loop())
        for _ in range(5):
            await asyncio.sleep(0)
        assert calls == []  # a job owns the printer
        monkeypatch.setattr(hardware, "print_in_progress", False)
        for _ in range(50):
            if calls:
                break
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert calls and all(calls)  # ran in a worker thread


def test_first_boot_marker_is_not_written_when_paper_is_out(monkeypatch, tmp_path):
    from app.drivers.printer_serial import PrinterPaperOutError

    marker = tmp_path / ".welcome_printed"
    monkeypatch.setattr(main, "_get_welcome_marker_path", lambda: str(marker))

    class OutOfPaper:
        def __getattr__(self, name):
            return lambda *a, **k: None

        def flush_buffer(self):
            raise PrinterPaperOutError("Printer is out of paper")

    monkeypatch.setattr(main, "printer", OutOfPaper())
    real_sleep = asyncio.sleep
    monkeypatch.setattr(main.asyncio, "sleep", lambda *_: real_sleep(0))

    asyncio.run(main.check_first_boot())

    # The welcome receipt must print on a later boot.
    assert not marker.exists()


def test_first_boot_marker_is_written_after_successful_print(monkeypatch, tmp_path):
    marker = tmp_path / ".welcome_printed"
    monkeypatch.setattr(main, "_get_welcome_marker_path", lambda: str(marker))

    class Printer:
        def __getattr__(self, name):
            return lambda *a, **k: None

    monkeypatch.setattr(main, "printer", Printer())
    real_sleep = asyncio.sleep
    monkeypatch.setattr(main.asyncio, "sleep", lambda *_: real_sleep(0))

    asyncio.run(main.check_first_boot())

    assert marker.exists()


def test_reset_all_settings_updates_the_printer_darkness(monkeypatch):
    import app.config as config_module
    from fastapi import BackgroundTasks

    darker = config_module.Settings(print_darkness="darker")
    monkeypatch.setattr(main, "settings", darker)
    monkeypatch.setattr(config_module, "settings", darker)

    asyncio.run(main.reset_settings(BackgroundTasks()))

    # The printer driver reads app.config.settings.
    assert config_module.settings.print_darkness == "normal"
    assert main.settings is config_module.settings


def test_transport_worker_also_skips_during_a_button_hold(monkeypatch):
    calls = []

    class Driver:
        def maintain_transport(self):
            calls.append(1)

    monkeypatch.setattr(main, "printer", Driver())
    monkeypatch.setattr(main, "PRINTER_TRANSPORT_CHECK_SECONDS", 0)
    monkeypatch.setattr(hardware, "shutting_down", False)
    monkeypatch.setattr(hardware, "hold_action_in_progress", True)
    monkeypatch.setattr(hardware, "hold_action_started_at", time.time())

    async def scenario():
        task = asyncio.create_task(main.printer_transport_loop())
        for _ in range(20):
            await asyncio.sleep(0.001)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert calls == []  # the 3 s hold cue must not wait behind upkeep


def test_health_reports_no_transport_when_printer_is_unavailable(monkeypatch):
    class Driver:
        transport_name = "serial"

        def is_available(self):
            return False

    monkeypatch.setattr(main, "printer", Driver())
    health = asyncio.run(main.health_check())
    assert health["components"]["printer_transport"] == "none"


def test_shutdown_budget_fits_the_service_stop_timeout():
    from app.drivers.printer_serial import PrinterDriver

    # scripts/setup_pi.sh sets TimeoutStopSec=10 for the service.
    total = (
        main.SHUTDOWN_PRINT_WAIT_SECONDS
        + main.SHUTDOWN_CANCEL_WAIT_SECONDS
        + PrinterDriver.CLOSE_LOCK_TIMEOUT
        + PrinterDriver.CLOSE_DRAIN_TIMEOUT
    )
    assert total < 10
