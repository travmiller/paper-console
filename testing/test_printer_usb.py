import errno
import os
import time

import pytest
from PIL import Image

import app.drivers.printer_serial as printer_serial
from app.drivers.printer_serial import PrinterDriver, PrinterTransportError
from app.drivers.printer_usb import UsbPrinterPort, UsbPrinterTimeout

from test_printer_transport import _FakeBusyHandle, _FakeSerial, _make_driver


def _make_usb_driver(fake_port):
    driver = _make_driver(fake_port)
    driver.transport = "usb"
    driver.port = "/dev/usb/lp0"
    return driver


def _fifo(tmp_path):
    path = tmp_path / "lp0"
    os.mkfifo(path)
    return path


# --- UsbPrinterPort ---------------------------------------------------------


def test_usb_port_writes_every_byte_and_reads_replies(tmp_path):
    path = _fifo(tmp_path)
    port = UsbPrinterPort(str(path), timeout=0.2, write_timeout=1.0)
    try:
        assert port.is_open
        assert port.write(b"\x1d\x76\x30\x00receipt") == 11
        # A FIFO opened read/write hands written bytes back to the reader.
        assert port.read(11) == b"\x1d\x76\x30\x00receipt"
        started = time.monotonic()
        assert port.read(1) == b""
        assert time.monotonic() - started >= 0.15
    finally:
        port.close()
    assert not port.is_open


def test_usb_port_write_times_out_when_printer_stops_accepting(tmp_path):
    # Nobody drains the FIFO, like a printer that is out of paper: the
    # write must give up after write_timeout instead of hanging the receipt.
    path = _fifo(tmp_path)
    port = UsbPrinterPort(str(path), timeout=0.1, write_timeout=0.2)
    try:
        with pytest.raises(UsbPrinterTimeout, match="accepted no data"):
            port.write(b"\x00" * (4 * 1024 * 1024))
    finally:
        port.close()


def test_usb_write_timeout_surfaces_as_transport_error(tmp_path):
    path = _fifo(tmp_path)
    port = UsbPrinterPort(str(path), timeout=0.1, write_timeout=0.2)
    driver = _make_usb_driver(port)
    try:
        with pytest.raises(PrinterTransportError, match="write failed"):
            driver._write(b"\x00" * (4 * 1024 * 1024))
    finally:
        port.close()


# --- Driver transport selection --------------------------------------------


def _no_sleep(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda *_: None)


def test_driver_prefers_usb_device_when_present(monkeypatch, tmp_path):
    _no_sleep(monkeypatch)
    path = _fifo(tmp_path)
    monkeypatch.setattr(printer_serial, "USB_PRINTER_DEVICE", str(path))

    def fail_serial(*args, **kwargs):
        raise AssertionError("serial must not be opened when USB is available")

    monkeypatch.setattr(printer_serial.serial, "Serial", fail_serial)

    driver = PrinterDriver(use_usb=True)
    try:
        assert driver.transport == "usb"
        assert driver.port == str(path)
        assert driver.is_available()
        assert isinstance(driver.ser, UsbPrinterPort)
    finally:
        driver.close()


def test_driver_falls_back_to_serial_without_usb_device(monkeypatch, tmp_path):
    _no_sleep(monkeypatch)
    monkeypatch.setattr(printer_serial, "USB_PRINTER_DEVICE", str(tmp_path / "missing"))
    opened = []

    def fake_serial(*args, **kwargs):
        opened.append(kwargs.get("port"))
        fake = _FakeSerial()
        fake.in_waiting = 0
        fake.reset_input_buffer = lambda: None
        fake.reset_output_buffer = lambda: None
        return fake

    monkeypatch.setattr(printer_serial.serial, "Serial", fake_serial)

    driver = PrinterDriver(port=None, use_usb=True)

    assert driver.transport == "serial"
    assert opened and opened[0] == driver.port


def test_explicit_serial_port_does_not_switch_to_usb(monkeypatch, tmp_path):
    _no_sleep(monkeypatch)
    path = _fifo(tmp_path)
    monkeypatch.setattr(printer_serial, "USB_PRINTER_DEVICE", str(path))
    fake = _FakeSerial()
    fake.in_waiting = 0
    fake.reset_input_buffer = lambda: None
    fake.reset_output_buffer = lambda: None
    monkeypatch.setattr(printer_serial.serial, "Serial", lambda *a, **k: fake)

    driver = PrinterDriver(port="/dev/serial0")

    assert driver.transport == "serial"
    assert driver.port == "/dev/serial0"


# --- Bitmap transport over USB ---------------------------------------------


def test_usb_send_bitmap_writes_whole_strips_and_ignores_busy_pin():
    fake = _FakeSerial()
    driver = _make_usb_driver(fake)
    # Over USB the DTR pin is never consulted, even if it reads busy.
    driver._busy_handle = _FakeBusyHandle([1])

    stats = driver._send_bitmap(Image.new("1", (384, 50), 1))

    strip_sizes = [8 + 48 * h + driver.RASTER_GUARD_BYTES for h in (24, 24, 2)]
    assert fake.write_calls == 3
    assert len(fake.written) == sum(strip_sizes)
    assert stats["transport"] == "usb"
    assert stats["strips"] == 3
    assert stats["busy_wait_events"] == 0
    assert driver._busy_handle.index == 0


def test_usb_send_bitmap_bytes_match_serial_encoding():
    image = Image.new("1", (384, 60), 1)
    image.paste(0, (0, 10, 200, 40))
    serial_port, usb_port = _FakeSerial(), _FakeSerial()

    _make_driver(serial_port)._send_bitmap(image)
    _make_usb_driver(usb_port)._send_bitmap(image)

    assert bytes(usb_port.written) == bytes(serial_port.written)


def test_usb_send_bitmap_still_cancels_between_strips():
    fake = _FakeSerial()
    driver = _make_usb_driver(fake)
    original_write = fake.write

    def cancel_after_first_strip(data):
        written = original_write(data)
        driver.request_cancel()
        return written

    fake.write = cancel_after_first_strip

    stats = driver._send_bitmap(Image.new("1", (384, 72), 0))

    assert len(fake.written) == 8 + 48 * 24 + driver.RASTER_GUARD_BYTES
    assert stats["cancelled"] is True
    assert stats["cancelled_after_strip"] == 1


def _prepare_flush(driver, monkeypatch):
    driver.print_buffer = [("text", "hello")]
    driver.max_lines = 0
    driver._max_lines_hit = False
    driver.cutter_feed_dots = 7 * 24
    monkeypatch.setattr(
        driver, "_render_unified_bitmap", lambda ops: Image.new("1", (384, 24), 1)
    )
    monkeypatch.setattr(driver, "wait_for_idle", lambda *a, **k: None)
    monkeypatch.setattr(driver, "check_paper", lambda: "ok")
    _no_sleep(monkeypatch)


def test_usb_cutter_feed_is_sent_as_blank_raster_rows(monkeypatch):
    # The printer ignores ESC d / ESC J while still printing buffered rows,
    # which is always the case right after a receipt over USB.
    fake = _FakeSerial()
    driver = _make_usb_driver(fake)
    _prepare_flush(driver, monkeypatch)

    driver.flush_buffer()

    receipt = 8 + 48 * 24 + driver.RASTER_GUARD_BYTES
    feed = bytes(fake.written[receipt:])
    assert feed == driver._encode_blank_rows(7 * 24)
    assert feed.startswith(b"\x1d\x76\x30\x00\x01\x00" + bytes([168, 0]))
    assert b"\x1b\x64" not in feed and b"\x1b\x4a" not in feed


def test_serial_cutter_feed_keeps_feed_commands(monkeypatch):
    fake = _FakeSerial()
    driver = _make_driver(fake)
    _prepare_flush(driver, monkeypatch)

    driver.flush_buffer()

    receipt = 8 + 48 * 24 + driver.RASTER_GUARD_BYTES
    assert bytes(fake.written[receipt:]).startswith(b"\x1b\x64\x07")


def test_encode_blank_rows_splits_tall_feeds():
    driver = _make_driver(_FakeSerial())
    encoded = driver._encode_blank_rows(300)

    first = b"\x1d\x76\x30\x00\x01\x00" + bytes([255, 0])
    assert encoded.startswith(first)
    second_at = 8 + 255 + driver.RASTER_GUARD_BYTES
    assert encoded[second_at : second_at + 8] == b"\x1d\x76\x30\x00\x01\x00" + bytes([45, 0])
    assert len(encoded) == 2 * (8 + driver.RASTER_GUARD_BYTES) + 300
    assert driver._encode_blank_rows(0) == b""


# --- Reconnecting between print jobs ----------------------------------------


def _fake_serial_factory(opened):
    def factory(*args, **kwargs):
        fake = _FakeSerial()
        fake.in_waiting = 0
        fake.reset_input_buffer = lambda: None
        fake.reset_output_buffer = lambda: None
        fake.close = lambda: setattr(fake, "is_open", False)
        opened.append(fake)
        return fake

    return factory


def test_dead_usb_handle_is_reopened_at_next_job(monkeypatch, tmp_path):
    _no_sleep(monkeypatch)
    path = _fifo(tmp_path)
    monkeypatch.setattr(printer_serial, "USB_PRINTER_DEVICE", str(path))
    driver = PrinterDriver(use_usb=True)
    first_port = driver.ser

    def unplugged(data):
        raise OSError(errno.ENODEV, "No such device")

    first_port.write = unplugged
    with pytest.raises(PrinterTransportError):
        driver._write(b"receipt")
    assert driver._transport_failed is True

    driver._refresh_transport()

    assert driver.transport == "usb"
    assert driver.ser is not first_port
    assert driver._transport_failed is False
    driver.close()


def test_write_timeout_does_not_count_as_unplugged(monkeypatch, tmp_path):
    _no_sleep(monkeypatch)
    path = _fifo(tmp_path)
    monkeypatch.setattr(printer_serial, "USB_PRINTER_DEVICE", str(path))
    driver = PrinterDriver(use_usb=True)
    port = driver.ser

    def stalled(data):
        raise UsbPrinterTimeout(errno.ETIMEDOUT, "accepted no data")

    port.write = stalled
    with pytest.raises(PrinterTransportError):
        driver._write(b"receipt")

    assert driver._transport_failed is False
    driver._refresh_transport()
    assert driver.ser is port
    driver.close()


def test_falls_back_to_serial_when_usb_device_disappears(monkeypatch, tmp_path):
    _no_sleep(monkeypatch)
    path = _fifo(tmp_path)
    monkeypatch.setattr(printer_serial, "USB_PRINTER_DEVICE", str(path))
    opened = []
    monkeypatch.setattr(printer_serial.serial, "Serial", _fake_serial_factory(opened))
    driver = PrinterDriver(use_usb=True)
    assert driver.transport == "usb"

    os.unlink(path)  # printer powered off: /dev/usb/lp0 goes away
    driver._refresh_transport()

    assert driver.transport == "serial"
    assert opened and driver.ser is opened[-1]


def test_switches_to_usb_when_printer_appears_after_startup(monkeypatch, tmp_path):
    _no_sleep(monkeypatch)
    path = tmp_path / "lp0"
    monkeypatch.setattr(printer_serial, "USB_PRINTER_DEVICE", str(path))
    opened = []
    monkeypatch.setattr(printer_serial.serial, "Serial", _fake_serial_factory(opened))
    driver = PrinterDriver(use_usb=True)
    assert driver.transport == "serial"
    serial_port = driver.ser

    os.mkfifo(path)  # printer switched on after the Pi booted
    driver._refresh_transport()

    assert driver.transport == "usb"
    assert isinstance(driver.ser, UsbPrinterPort)
    assert serial_port.is_open is False
    driver.close()


def test_job_start_refreshes_transport(monkeypatch, tmp_path):
    _no_sleep(monkeypatch)
    path = tmp_path / "lp0"
    monkeypatch.setattr(printer_serial, "USB_PRINTER_DEVICE", str(path))
    monkeypatch.setattr(printer_serial.serial, "Serial", _fake_serial_factory([]))
    driver = PrinterDriver(use_usb=True)
    os.mkfifo(path)

    driver.reset_buffer()

    assert driver.transport == "usb"
    driver.close()


def test_serial_is_never_opened_when_not_allowed(monkeypatch, tmp_path):
    _no_sleep(monkeypatch)
    monkeypatch.setattr(printer_serial, "USB_PRINTER_DEVICE", str(tmp_path / "missing"))
    opened = []
    monkeypatch.setattr(printer_serial.serial, "Serial", _fake_serial_factory(opened))

    driver = PrinterDriver(use_usb=True, allow_serial=False)
    driver._refresh_transport()

    assert opened == []
    assert driver.is_available() is False


def test_incident_records_transport_without_baud_on_usb(monkeypatch, tmp_path):
    incident_path = tmp_path / "printer-incidents.log"
    monkeypatch.setenv("PC1_PRINTER_INCIDENT_LOG", str(incident_path))
    driver = _make_usb_driver(_FakeSerial())

    driver._record_transport_incident("paper_out", height=10)

    import json

    record = json.loads(incident_path.read_text())
    assert record["transport"] == "usb"
    assert "baudrate" not in record


@pytest.mark.parametrize(
    "pending,transport,suppressed",
    [(False, "serial", False), (True, "serial", True), (True, "usb", False)],
)
def test_uart_migration_only_suppresses_serial_printing(monkeypatch, pending, transport, suppressed):
    from types import SimpleNamespace

    import app.hardware as hardware

    monkeypatch.setattr(hardware, "printer_uart_reboot_pending", pending)
    monkeypatch.setattr(hardware, "printer", SimpleNamespace(transport=transport))

    assert hardware.printer_output_suppressed() is suppressed
