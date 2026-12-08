"""Regression tests for printer recovery: partial writes, reconnects, drains,
hot-plug, shutdown and darkness after a reconnect."""

import errno
import os
import threading
import time
from types import SimpleNamespace

import pytest
from PIL import Image

import app.config
import app.drivers.printer_serial as printer_serial
from app.drivers.printer_serial import PrinterDriver, PrinterTransportError
from app.drivers.printer_usb import UsbPrinterPort, UsbPrinterTimeout

from test_printer_transport import _FakeSerial, _make_driver

GS_V0 = b"\x1d\x76\x30\x00"
DARK_PRESET = bytes([0x1B, 0x37, 11, 120, 40, 0x12, 0x23, 0x4A])


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda *_: None)


@pytest.fixture
def dark_setting(monkeypatch):
    monkeypatch.setattr(app.config, "settings", SimpleNamespace(print_darkness="dark"))


def _fifo(tmp_path, name="lp0"):
    path = tmp_path / name
    os.mkfifo(path)
    return path


def _drain_fifo(port):
    port.timeout = 0.01
    data = b""
    while True:
        chunk = port.read(65536)
        if not chunk:
            return data
        data += chunk


class _StallingPort(_FakeSerial):
    """Accepts ``accept`` bytes of the next big write, then times out."""

    def __init__(self, accept):
        super().__init__()
        self.accept = accept
        self.stalled = False

    def write(self, data):
        raw = bytes(data)
        if not self.stalled and len(raw) > self.accept:
            self.stalled = True
            self.written.extend(raw[: self.accept])
            raise UsbPrinterTimeout(errno.ETIMEDOUT, "stalled", bytes_written=self.accept)
        return super().write(raw)


def _usb_driver(port):
    driver = _make_driver(port)
    driver.transport = "usb"
    return driver


def _prepare_flush(driver, monkeypatch, *, feed_dots=0):
    driver.print_buffer = [("text", "hello")]
    driver.max_lines = 0
    driver._max_lines_hit = False
    driver.cutter_feed_dots = feed_dots
    monkeypatch.setattr(
        driver, "_render_unified_bitmap", lambda ops: Image.new("1", (384, 24), 1)
    )
    monkeypatch.setattr(driver, "wait_for_idle", lambda *a, **k: None)
    monkeypatch.setattr(driver, "check_paper", lambda: "ok")


# --- 2. Partial USB writes ---------------------------------------------------


def test_usb_timeout_reports_the_bytes_the_printer_accepted(tmp_path):
    path = _fifo(tmp_path)
    port = UsbPrinterPort(str(path), timeout=0.1, write_timeout=0.2)
    try:
        with pytest.raises(UsbPrinterTimeout) as info:
            port.write(b"\x00" * (4 * 1024 * 1024))
        assert 0 < info.value.bytes_written < 4 * 1024 * 1024
    finally:
        port.close()


def test_write_counts_partial_bytes_from_a_usb_timeout():
    driver = _usb_driver(_StallingPort(accept=100))

    with pytest.raises(PrinterTransportError) as info:
        driver._write(b"\x01" * 500)

    assert info.value.bytes_written == 100
    assert "100/500" in str(info.value)


def test_usb_stall_owes_a_full_strip_of_nul_before_the_next_command():
    # usblp counts a queued transfer as written, so the reported byte count
    # does not say where the printer stopped. A whole strip of NULs finishes
    # any raster command it could be inside.
    port = _StallingPort(accept=300)
    driver = _usb_driver(port)

    with pytest.raises(PrinterTransportError):
        driver._send_bitmap(Image.new("1", (384, 24), 0))

    assert driver._resync_bytes == driver.RASTER_RESYNC_BYTES == 8 + 48 * 24 + 4
    port.written.clear()

    driver._usb_stalled = False  # the printer accepts data again
    driver._write(b"\x10\x04\x04")  # the next thing sent, e.g. a paper query

    assert bytes(port.written) == b"\x00" * driver.RASTER_RESYNC_BYTES + b"\x10\x04\x04"
    assert driver._resync_bytes == 0


def test_partial_strip_on_serial_owes_the_rest_of_the_command():
    port = _FakeSerial(fail_after=200)
    driver = _make_driver(port)
    strip = 8 + 48 * 24 + driver.RASTER_GUARD_BYTES

    with pytest.raises(PrinterTransportError):
        driver._send_bitmap(Image.new("1", (384, 24), 0))

    assert driver._resync_bytes == strip - 200


def test_padding_that_fails_stays_owed():
    port = _StallingPort(accept=10)
    driver = _usb_driver(port)
    driver._resync_bytes = 50

    with pytest.raises(PrinterTransportError):
        driver._write(b"\x1b\x40")

    assert driver._resync_bytes == 40
    assert bytes(port.written) == b"\x00" * 10


def test_serial_strip_that_never_started_owes_nothing():
    port = _FakeSerial(fail_after=0)
    driver = _make_driver(port)

    with pytest.raises(PrinterTransportError):
        driver._send_bitmap(Image.new("1", (384, 24), 0))

    # The printer is not inside a raster command, so no padding is needed.
    assert driver._resync_bytes == 0


def test_unplugged_usb_logs_loss_once(monkeypatch, tmp_path, caplog):
    path = _fifo(tmp_path)
    monkeypatch.setattr(printer_serial, "USB_PRINTER_DEVICE", str(path))
    driver = PrinterDriver(use_usb=True, allow_serial=False)
    os.unlink(path)

    with caplog.at_level("WARNING"):
        for _ in range(3):
            driver.maintain_transport()

    assert caplog.text.count("connection lost") == 1
    assert driver.is_available() is False


# --- 3. Darkness across reconnects -------------------------------------------


def test_reconnect_inside_flush_reapplies_darkness_before_bitmap(
    monkeypatch, tmp_path, dark_setting
):
    path = _fifo(tmp_path)
    monkeypatch.setattr(printer_serial, "USB_PRINTER_DEVICE", str(path))
    driver = PrinterDriver(use_usb=True)
    try:
        driver._applied_darkness = "dark"  # applied before the power-cycle
        old_port = driver.ser
        _drain_fifo(old_port)
        driver._transport_failed = True  # printer power-cycled while rendering
        _prepare_flush(driver, monkeypatch)

        driver.flush_buffer()

        assert driver.ser is not old_port
        sent = _drain_fifo(driver.ser)
        assert sent.index(b"\x1b\x40") < sent.index(DARK_PRESET) < sent.index(GS_V0)
    finally:
        driver.close()


def test_usb_appearing_during_render_still_prints_dark(monkeypatch, tmp_path, dark_setting):
    path = tmp_path / "lp0"
    monkeypatch.setattr(printer_serial, "USB_PRINTER_DEVICE", str(path))
    serial_port = _FakeSerial()
    serial_port.close = lambda: setattr(serial_port, "is_open", False)
    driver = PrinterDriver(use_usb=True, init_serial=False)
    driver.ser = serial_port
    driver._auto_reconnect = True
    driver.reset_buffer()  # job starts on serial
    os.mkfifo(path)  # USB printer switched on while the receipt renders
    _prepare_flush(driver, monkeypatch)
    try:
        driver.flush_buffer()

        assert driver.transport == "usb"
        sent = _drain_fifo(driver.ser)
        assert sent.index(DARK_PRESET) < sent.index(GS_V0)
    finally:
        driver.close()


def test_serial_resends_darkness_preset_every_job(monkeypatch, dark_setting):
    port = _FakeSerial()
    driver = _make_driver(port)

    for _ in range(2):
        _prepare_flush(driver, monkeypatch)
        driver.flush_buffer()

    # Serial cannot see a printer power-cycle, so the preset goes every job.
    assert bytes(port.written).count(DARK_PRESET) == 2


def test_usb_also_resends_darkness_every_job(monkeypatch, dark_setting):
    # A brown-out can reset the printer without re-enumerating USB.
    port = _FakeSerial()
    driver = _usb_driver(port)

    for _ in range(2):
        _prepare_flush(driver, monkeypatch)
        driver.flush_buffer()

    assert bytes(port.written).count(DARK_PRESET) == 2


# --- 4. USB present but unusable ---------------------------------------------


def _serial_factory(opened):
    def factory(*args, **kwargs):
        fake = _FakeSerial()
        fake.in_waiting = 0
        fake.reset_input_buffer = lambda: None
        fake.reset_output_buffer = lambda: None
        fake.close = lambda: setattr(fake, "is_open", False)
        opened.append(fake)
        return fake

    return factory


def test_unopenable_usb_falls_through_to_serial_recovery(monkeypatch, tmp_path):
    path = tmp_path / "lp0"
    path.write_bytes(b"")
    monkeypatch.setattr(printer_serial, "USB_PRINTER_DEVICE", str(path))

    def busy(*args, **kwargs):
        raise OSError(errno.EBUSY, "Device or resource busy")

    monkeypatch.setattr(printer_serial, "UsbPrinterPort", busy)
    opened = []
    monkeypatch.setattr(printer_serial.serial, "Serial", _serial_factory(opened))
    driver = PrinterDriver(use_usb=True, init_serial=False)
    driver._auto_reconnect = True  # serial failed at boot: no transport yet

    driver._refresh_transport()

    assert driver.transport == "serial"
    assert opened and driver.ser is opened[-1]


def test_serial_is_kept_when_usb_fails_to_initialise(monkeypatch, tmp_path):
    path = _fifo(tmp_path)
    monkeypatch.setattr(printer_serial, "USB_PRINTER_DEVICE", str(path))
    serial_port = _FakeSerial()
    serial_port.close = lambda: setattr(serial_port, "is_open", False)
    driver = PrinterDriver(use_usb=True, init_serial=False)
    driver.ser = serial_port
    driver._auto_reconnect = True
    real_init = driver._initialize_printer

    def init_fails_on_usb():
        if driver.transport == "usb":
            return False  # device vanished while it was being set up
        return real_init()

    monkeypatch.setattr(driver, "_initialize_printer", init_fails_on_usb)

    driver._refresh_transport()

    assert driver.transport == "serial"
    assert driver.ser is serial_port
    assert serial_port.is_open is True
    assert driver.port != str(path)


# --- 7. Availability after unplug --------------------------------------------


def test_usb_is_unavailable_once_the_device_node_disappears(monkeypatch, tmp_path):
    path = _fifo(tmp_path)
    monkeypatch.setattr(printer_serial, "USB_PRINTER_DEVICE", str(path))
    port = _FakeSerial()
    driver = _usb_driver(port)
    assert driver.is_available() is True

    os.unlink(path)

    assert driver.is_available() is False
    assert port.written == bytearray()  # a file check, no printer I/O


def test_usb_is_unavailable_after_transport_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(printer_serial, "USB_PRINTER_DEVICE", str(_fifo(tmp_path)))
    driver = _usb_driver(_FakeSerial())

    driver._transport_failed = True

    assert driver.is_available() is False


# --- 8. Hot-plug between jobs ------------------------------------------------


def test_maintain_transport_picks_up_usb_plugged_in_after_boot(monkeypatch, tmp_path):
    path = tmp_path / "lp0"
    monkeypatch.setattr(printer_serial, "USB_PRINTER_DEVICE", str(path))
    # UART migration pending: serial is off limits, USB absent at boot.
    driver = PrinterDriver(use_usb=True, allow_serial=False)
    assert driver.is_available() is False

    os.mkfifo(path)
    driver.maintain_transport()

    try:
        assert driver.transport == "usb"
        assert driver.is_available() is True
    finally:
        driver.close()


def test_maintain_transport_never_waits_behind_a_receipt(monkeypatch, tmp_path):
    monkeypatch.setattr(printer_serial, "USB_PRINTER_DEVICE", str(tmp_path / "lp0"))
    driver = PrinterDriver(use_usb=True, allow_serial=False)
    os.mkfifo(tmp_path / "lp0")
    holding = threading.Event()
    release = threading.Event()

    def job():
        with driver._io_lock:
            holding.set()
            release.wait(2)

    worker = threading.Thread(target=job)
    worker.start()
    try:
        assert holding.wait(2)
        started = time.monotonic()
        driver.maintain_transport()
        assert time.monotonic() - started < 0.5
        assert driver.transport != "usb"  # left to the job
    finally:
        release.set()
        worker.join(2)
        driver.close()


def test_maintain_transport_clears_paper_out_after_reload():
    from test_printer_paper import _StatusSerial

    port = _StatusSerial([0x12])
    driver = _make_driver(port)
    driver._auto_reconnect = True
    driver._use_usb = False
    driver._allow_serial = True
    driver.paper_out = True

    driver.maintain_transport()

    assert driver.paper_out is False


def test_uart_migration_keeps_real_driver_without_serial():
    import app.hardware as hardware

    driver_cls, kwargs = hardware.select_printer_driver(True, True)

    assert driver_cls is PrinterDriver
    assert kwargs == {"allow_serial": False}
    assert hardware.select_printer_driver(True, False) == (PrinterDriver, {})


# --- 9. USB drain -------------------------------------------------------------


def test_usb_flush_waits_for_the_last_transfer_and_times_out(tmp_path):
    path = _fifo(tmp_path)
    port = UsbPrinterPort(str(path), timeout=0.1, write_timeout=0.2)
    try:
        port.flush(timeout=0.1)  # nothing pending: returns at once
        with pytest.raises(UsbPrinterTimeout):
            port.write(b"\x00" * (4 * 1024 * 1024))  # fill the pipe
        with pytest.raises(UsbPrinterTimeout, match="last transfer"):
            port.flush(timeout=0.1)
    finally:
        port.close()


class _CountingFlushPort(_FakeSerial):
    def __init__(self, flush_error=None):
        super().__init__()
        self.flush_error = flush_error
        self.flush_timeouts = []

    def flush(self, timeout=None):
        self.flush_calls += 1
        self.flush_timeouts.append(timeout)
        if self.flush_error:
            raise self.flush_error


def test_usb_receipt_drains_once_at_completion(monkeypatch):
    port = _CountingFlushPort()
    driver = _usb_driver(port)
    _prepare_flush(driver, monkeypatch, feed_dots=48)
    tall = Image.new("1", (384, 72), 1)
    monkeypatch.setattr(driver, "_render_unified_bitmap", lambda ops: tall)

    driver.flush_buffer()

    # No per-strip drain over USB, one drain after the cutter feed.
    assert port.flush_calls == 1


def test_usb_cancel_drains(monkeypatch):
    port = _CountingFlushPort()
    driver = _usb_driver(port)
    _prepare_flush(driver, monkeypatch)
    monkeypatch.setattr(driver, "_send_bitmap", lambda img: {"cancelled": True})

    driver.flush_buffer()

    assert port.flush_calls == 1


def test_usb_drain_error_marks_device_gone(monkeypatch):
    port = _CountingFlushPort(flush_error=OSError(errno.ENODEV, "No such device"))
    driver = _usb_driver(port)
    _prepare_flush(driver, monkeypatch)

    with pytest.raises(PrinterTransportError, match="drain"):
        driver.flush_buffer()

    assert driver._transport_failed is True


def test_close_drains_usb_before_closing():
    port = _CountingFlushPort()
    port.close = lambda: setattr(port, "is_open", False)
    driver = _usb_driver(port)

    driver.close()

    assert port.flush_calls == 1
    assert port.flush_timeouts == [driver.CLOSE_DRAIN_TIMEOUT]
    assert driver.ser is None


# --- 10. Shutdown -------------------------------------------------------------


def test_close_waits_for_io_lock_and_disables_reconnect(monkeypatch, tmp_path):
    path = _fifo(tmp_path)
    monkeypatch.setattr(printer_serial, "USB_PRINTER_DEVICE", str(path))
    driver = PrinterDriver(use_usb=True)
    port = driver.ser
    in_init = threading.Event()
    release = threading.Event()
    seen_open = []

    def worker():
        with driver._io_lock:  # e.g. initialising a replacement handle
            in_init.set()
            release.wait(2)
            seen_open.append(port.is_open)

    thread = threading.Thread(target=worker)
    thread.start()
    assert in_init.wait(2)
    closer = threading.Thread(target=driver.close)
    closer.start()
    deadline = time.monotonic() + 2
    while not driver._closing and time.monotonic() < deadline:
        pass
    threading.Event().wait(0.1)
    assert closer.is_alive()  # blocked on the I/O lock
    release.set()
    thread.join(2)
    closer.join(2)

    assert seen_open == [True]  # not closed under the worker's feet
    assert driver.ser is None
    driver._refresh_transport()
    driver.maintain_transport()
    assert driver.ser is None  # no reconnect after shutdown


def test_shutdown_refuses_new_jobs_and_waits_for_active_one(monkeypatch):
    import app.hardware as hardware

    monkeypatch.setattr(hardware, "shutting_down", False)
    monkeypatch.setattr(hardware, "print_in_progress", True)
    monkeypatch.setattr(hardware, "hold_action_in_progress", False)
    monkeypatch.setattr(hardware, "printer", SimpleNamespace())
    finished = threading.Timer(0.1, lambda: setattr(hardware, "print_in_progress", False))
    finished.start()

    assert hardware.begin_shutdown(timeout=2) is True
    assert hardware.try_begin_print_job() is False
    assert hardware.reserve_hold_action() is False


# --- Second review: shutdown --------------------------------------------------


def test_close_does_not_block_when_the_lock_is_never_released(monkeypatch, tmp_path):
    monkeypatch.setattr(printer_serial, "USB_PRINTER_DEVICE", str(_fifo(tmp_path)))
    driver = PrinterDriver(use_usb=True)
    monkeypatch.setattr(driver, "CLOSE_LOCK_TIMEOUT", 0.1)
    stuck = threading.Event()
    release = threading.Event()

    def stuck_job():
        with driver._io_lock:
            stuck.set()
            release.wait(5)

    worker = threading.Thread(target=stuck_job)
    worker.start()
    try:
        assert stuck.wait(2)
        started = time.monotonic()
        driver.close()
        # The drain would take the same lock again; it must be skipped.
        assert time.monotonic() - started < 1.0
        assert driver.ser is None
    finally:
        release.set()
        worker.join(2)


def test_refresh_queued_behind_close_does_not_reopen(monkeypatch, tmp_path):
    monkeypatch.setattr(printer_serial, "USB_PRINTER_DEVICE", str(_fifo(tmp_path)))
    opened = []
    monkeypatch.setattr(printer_serial.serial, "Serial", _serial_factory(opened))
    driver = PrinterDriver(use_usb=True)
    monkeypatch.setattr(driver, "CLOSE_LOCK_TIMEOUT", 0.05)
    driver._transport_failed = True  # a refresh would reconnect (serial fallback)
    holding = threading.Event()
    release = threading.Event()

    def job():
        with driver._io_lock:
            holding.set()
            release.wait(5)

    holder = threading.Thread(target=job)
    holder.start()
    assert holding.wait(2)
    # This refresh passes its first reconnect check, then waits for the lock.
    refresher = threading.Thread(target=driver._refresh_transport)
    refresher.start()
    threading.Event().wait(0.05)
    driver.close()  # gives up on the lock and returns first
    release.set()
    holder.join(5)
    refresher.join(5)

    assert driver.ser is None  # the queued refresh must not reopen it
    assert opened == []


# --- Second review: USB failures must not look like success ------------------


def test_failed_usb_cutter_feed_fails_the_receipt(monkeypatch):
    port = _FakeSerial()
    driver = _usb_driver(port)
    _prepare_flush(driver, monkeypatch, feed_dots=48)
    real_write = port.write

    def unplug_on_feed(data):
        if bytes(data).startswith(b"\x1d\x76\x30\x00\x01\x00"):  # 1-byte-wide feed rows
            raise OSError(errno.ENODEV, "No such device")
        return real_write(data)

    port.write = unplug_on_feed

    with pytest.raises(PrinterTransportError):
        driver.flush_buffer()
    assert driver._transport_failed is True


def test_usb_drain_treats_hangup_as_an_error(monkeypatch, tmp_path):
    import app.drivers.printer_usb as printer_usb

    port = UsbPrinterPort(str(_fifo(tmp_path)), timeout=0.1, write_timeout=0.2)

    class HungUp:
        def register(self, fd, mask):
            self.fd = fd

        def poll(self, timeout):
            return [(self.fd, printer_usb.select.POLLOUT | printer_usb.select.POLLHUP)]

    monkeypatch.setattr(printer_usb.select, "poll", HungUp)
    try:
        with pytest.raises(OSError) as info:
            port.flush(timeout=0.1)
        assert info.value.errno == errno.EIO
        assert not isinstance(info.value, UsbPrinterTimeout)
    finally:
        port.close()


def test_short_write_then_eio_keeps_the_byte_count(monkeypatch, tmp_path):
    import app.drivers.printer_usb as printer_usb

    port = UsbPrinterPort(str(_fifo(tmp_path)), timeout=0.1, write_timeout=0.2)
    calls = []

    def write(fd, data):
        calls.append(len(data))
        if len(calls) == 1:
            return 3
        raise OSError(errno.EIO, "I/O error")

    monkeypatch.setattr(printer_usb.os, "write", write)
    try:
        with pytest.raises(OSError) as info:
            port.write(b"\x1d\x76\x30\x00\x30\x00")
        assert info.value.bytes_written == 3
        driver = _usb_driver(port)
        calls.clear()
        with pytest.raises(PrinterTransportError) as info:
            driver._write(b"\x1d\x76\x30\x00\x30\x00")
        assert info.value.bytes_written == 3
        assert driver._transport_failed is True
    finally:
        monkeypatch.undo()
        port.close()


@pytest.mark.parametrize("cut", range(1, 9))
def test_nul_padding_never_leaves_a_header_waiting_for_data(cut):
    # Whatever prefix of a strip's 8-byte header reached the printer, padding
    # the rest of the strip with NUL either restores the real height (so the
    # padding fills the payload exactly) or gives a zero-height image (so the
    # remaining NULs are ignored in command mode). Nothing spills into the
    # next command either way.
    driver = _make_driver(_FakeSerial())
    command = driver._encode_raster_strip(Image.new("1", (384, 24), 0))
    padded = command[:cut] + b"\x00" * (len(command) - cut)
    x = padded[4] | (padded[5] << 8)
    y = padded[6] | (padded[7] << 8)
    payload = x * y
    assert payload in (0, 48 * 24)
    assert 8 + payload <= len(padded)


def test_usb_stall_fails_later_writes_fast():
    class StuckPort(_FakeSerial):
        def flush(self, timeout=None):
            raise UsbPrinterTimeout(errno.ETIMEDOUT, "still stuck")

    port = StuckPort()
    driver = _usb_driver(port)
    driver._usb_stalled = True

    with pytest.raises(PrinterTransportError, match="still not accepting"):
        driver._write(b"\x1c\x2e")
    assert port.write_calls == 0  # no 10 s wait on the write itself


def test_usb_stall_clears_once_the_printer_accepts_data():
    port = _CountingFlushPort()
    driver = _usb_driver(port)
    driver._usb_stalled = True

    driver._write(b"\x1c\x2e")

    assert driver._usb_stalled is False
    assert bytes(port.written) == b"\x1c\x2e"


# --- Second review: re-initialising USB --------------------------------------


def test_usb_init_finishes_any_open_raster_command(monkeypatch, tmp_path):
    path = _fifo(tmp_path)
    monkeypatch.setattr(printer_serial, "USB_PRINTER_DEVICE", str(path))
    driver = PrinterDriver(use_usb=True)
    try:
        sent = _drain_fifo(driver.ser)
        # A transfer discarded on close can leave the printer mid-strip.
        assert sent.startswith(b"\x00" * driver.RASTER_RESYNC_BYTES + b"\x1b\x40")
    finally:
        driver.close()


def test_replugged_usb_node_is_detected_without_a_job(monkeypatch, tmp_path):
    path = _fifo(tmp_path)
    monkeypatch.setattr(printer_serial, "USB_PRINTER_DEVICE", str(path))
    driver = PrinterDriver(use_usb=True, allow_serial=False)
    old_port = driver.ser
    try:
        os.unlink(path)
        os.mkfifo(path)  # replugged between checks: same path, new node
        assert driver.is_available() is False

        driver.maintain_transport()

        assert driver.ser is not old_port
        assert driver.is_available() is True
    finally:
        driver.close()


def test_usb_init_failure_is_not_swallowed(monkeypatch, tmp_path):
    path = _fifo(tmp_path)
    monkeypatch.setattr(printer_serial, "USB_PRINTER_DEVICE", str(path))
    serial_port = _FakeSerial()
    driver = PrinterDriver(use_usb=True, init_serial=False)
    driver.ser = serial_port
    driver._auto_reconnect = True
    real_write_all = driver._write_all

    def fail_ascii_mode(data):
        if driver.transport == "usb" and data == b"\x1c\x2e":
            raise PrinterTransportError("vanished during setup")
        return real_write_all(data)

    monkeypatch.setattr(driver, "_write_all", fail_ascii_mode)

    driver._refresh_transport()

    assert driver.transport == "serial"
    assert driver.ser is serial_port


def test_usb_failure_backs_off_and_warns_once(monkeypatch, tmp_path, caplog):
    path = tmp_path / "lp0"
    path.write_bytes(b"")
    monkeypatch.setattr(printer_serial, "USB_PRINTER_DEVICE", str(path))
    attempts = []

    def denied(*args, **kwargs):
        attempts.append(1)
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(printer_serial, "UsbPrinterPort", denied)
    driver = PrinterDriver(use_usb=True, allow_serial=False, init_serial=False)
    driver._auto_reconnect = True

    with caplog.at_level("WARNING"):
        driver._refresh_transport()
        driver._refresh_transport()  # within the back-off: not retried
        assert len(attempts) == 1
        driver._usb_retry_after = 0.0  # back-off elapsed
        driver._refresh_transport()

    assert len(attempts) == 2
    assert caplog.text.count("could not be opened") == 1


# --- Second review: feeds over USB --------------------------------------------


@pytest.mark.parametrize("call", ["blip", "feed_dots", "feed_direct"])
def test_usb_feeds_are_blank_raster_rows(call):
    port = _FakeSerial()
    driver = _usb_driver(port)

    getattr(driver, call)()

    sent = bytes(port.written)
    assert sent.startswith(b"\x1d\x76\x30\x00\x01\x00")
    assert b"\x1b\x4a" not in sent and b"\x1b\x64" not in sent
