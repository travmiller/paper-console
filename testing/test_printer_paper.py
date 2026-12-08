import json
import time

import pytest
from PIL import Image

from app.drivers.printer_serial import PrinterPaperOutError, PrinterTransportError

from test_printer_transport import _FakeSerial, _make_driver


class _StatusSerial(_FakeSerial):
    """Fake port that answers DLE EOT 4 with queued status bytes."""

    def __init__(self, replies):
        super().__init__()
        self.replies = list(replies)  # None = no reply to that query
        self.pending = b""
        self.timeout = 1.0
        self.queries = 0

    def write(self, data):
        written = super().write(data)
        if bytes(data) == b"\x10\x04\x04":
            self.queries += 1
            reply = self.replies.pop(0) if self.replies else None
            if reply is not None:
                self.pending += bytes([reply])
        return written

    def read(self, size=1):
        data, self.pending = self.pending[:size], self.pending[size:]
        return data

    def reset_input_buffer(self):
        self.pending = b""


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda *_: None)


@pytest.mark.parametrize(
    "reply,expected",
    [(0x12, "ok"), (0x72, "out"), (0x1E, "ok")],  # 0x1E: near-end only, still printable
)
def test_check_paper_reads_paper_end_bits(reply, expected):
    driver = _make_driver(_StatusSerial([reply]))

    assert driver.check_paper() == expected
    assert driver.paper_out is (expected == "out")


def test_check_paper_retries_missed_replies():
    port = _StatusSerial([None, 0x72])
    driver = _make_driver(port)

    assert driver.check_paper() == "out"
    assert port.queries == 2


def test_check_paper_is_unknown_when_printer_never_answers():
    port = _StatusSerial([None, None, None, None])
    driver = _make_driver(port)

    assert driver.check_paper() == "unknown"
    assert port.queries == driver.PAPER_STATUS_ATTEMPTS
    assert driver.paper_out is False


def test_stale_reply_is_discarded_before_querying():
    port = _StatusSerial([0x12])
    port.pending = bytes([0x72])  # leftover from an earlier, unrelated query
    driver = _make_driver(port)

    assert driver.check_paper() == "ok"


def _prepare_flush(driver, monkeypatch):
    driver.print_buffer = [("text", "hello")]
    driver.max_lines = 0
    driver._max_lines_hit = False
    driver.cutter_feed_dots = 0
    monkeypatch.setattr(
        driver, "_render_unified_bitmap", lambda ops: Image.new("1", (384, 24), 1)
    )
    monkeypatch.setattr(driver, "wait_for_idle", lambda *a, **k: None)


def test_flush_refuses_receipt_when_paper_is_out(monkeypatch, tmp_path):
    incident_path = tmp_path / "printer-incidents.log"
    monkeypatch.setenv("PC1_PRINTER_INCIDENT_LOG", str(incident_path))
    port = _StatusSerial([0x72])
    driver = _make_driver(port)
    _prepare_flush(driver, monkeypatch)

    # Callers (webhook, email, Slack, first boot) only see failure through an
    # exception; returning normally would make them drop the content.
    with pytest.raises(PrinterPaperOutError) as excinfo:
        driver.flush_buffer()

    assert excinfo.value.bytes_written == 0  # nothing reached the paper
    assert b"\x1d\x76\x30\x00" not in bytes(port.written)  # no raster sent
    assert driver.last_transport_stats["paper_out"] is True
    assert driver.print_buffer == []
    records = [json.loads(line) for line in incident_path.read_text().splitlines()]
    assert records[-1]["event"] == "paper_out"


@pytest.mark.parametrize("replies", [[0x12], [None, None, None]])
def test_flush_prints_when_paper_is_ok_or_unknown(monkeypatch, replies):
    port = _StatusSerial(replies)
    driver = _make_driver(port)
    _prepare_flush(driver, monkeypatch)

    driver.flush_buffer()

    assert b"\x1d\x76\x30\x00" in bytes(port.written)


def test_paper_running_out_during_receipt_is_an_incident_and_an_error(
    monkeypatch, tmp_path
):
    incident_path = tmp_path / "printer-incidents.log"
    monkeypatch.setenv("PC1_PRINTER_INCIDENT_LOG", str(incident_path))
    port = _StatusSerial([0x12, 0x72])  # loaded before the receipt, out after it
    driver = _make_driver(port)
    _prepare_flush(driver, monkeypatch)

    with pytest.raises(PrinterPaperOutError, match="during the receipt") as excinfo:
        driver.flush_buffer()

    assert excinfo.value.bytes_written > 0  # partly printed

    assert b"\x1d\x76\x30\x00" in bytes(port.written)  # the receipt was sent
    assert driver.paper_out is True
    records = [json.loads(line) for line in incident_path.read_text().splitlines()]
    assert records[-1]["event"] == "paper_out_during_print"


def test_paper_out_error_is_a_transport_error():
    # Existing handlers that catch PrinterTransportError keep working.
    assert issubclass(PrinterPaperOutError, PrinterTransportError)


def test_serial_without_replies_stops_paper_queries_for_the_session():
    port = _StatusSerial([None] * 10)
    driver = _make_driver(port)

    assert driver.check_paper() == "unknown"
    assert port.queries == driver.PAPER_STATUS_ATTEMPTS

    # No RX wire: later receipts must not pay ~0.9 s for queries again.
    assert driver.check_paper() == "unknown"
    assert port.queries == driver.PAPER_STATUS_ATTEMPTS


def test_usb_keeps_querying_paper_after_a_missed_reply():
    port = _StatusSerial([None, None, None, 0x12])
    driver = _make_driver(port)
    driver.transport = "usb"

    assert driver.check_paper() == "unknown"
    assert driver.check_paper() == "ok"


def test_one_missed_reply_on_serial_does_not_disable_queries():
    port = _StatusSerial([None, 0x12, 0x12])
    driver = _make_driver(port)

    assert driver.check_paper() == "ok"
    assert driver.check_paper() == "ok"
    assert driver._paper_query_disabled is False


# --- Second review: the cached paper state ------------------------------------


def test_missed_reply_keeps_a_confirmed_paper_out():
    port = _StatusSerial([0x72, None, None, None])
    driver = _make_driver(port)
    driver.transport = "usb"

    assert driver.check_paper() == "out"
    assert driver.check_paper() == "unknown"
    assert driver.paper_out is True  # only a real reply clears it


def test_flush_refuses_on_unknown_while_paper_out_is_cached(monkeypatch):
    port = _StatusSerial([None, None, None])
    driver = _make_driver(port)
    driver.transport = "usb"
    driver.paper_out = True
    _prepare_flush(driver, monkeypatch)

    with pytest.raises(PrinterPaperOutError):
        driver.flush_buffer()
    assert b"\x1d\x76\x30\x00" not in bytes(port.written)


def test_serial_that_answered_once_keeps_querying():
    port = _StatusSerial([0x12, None, None, None, 0x12])
    driver = _make_driver(port)

    assert driver.check_paper() == "ok"
    assert driver.check_paper() == "unknown"  # printer briefly silent
    assert driver._paper_query_disabled is False
    assert driver.check_paper() == "ok"


def test_disabled_serial_queries_retry_now_and_then():
    port = _StatusSerial([None] * 3 + [0x72])
    driver = _make_driver(port)
    assert driver.check_paper() == "unknown"
    assert driver._paper_query_disabled is True

    for _ in range(driver.PAPER_QUERY_RETRY_EVERY - 1):
        assert driver.check_paper() == "unknown"
    assert port.queries == driver.PAPER_STATUS_ATTEMPTS  # skipped meanwhile

    # The printer was only booting: the periodic retry finds it.
    assert driver.check_paper() == "out"
    assert driver._paper_query_disabled is False


def test_paper_out_during_receipt_is_in_transport_stats(monkeypatch, tmp_path):
    monkeypatch.setenv("PC1_PRINTER_INCIDENT_LOG", str(tmp_path / "incidents.log"))
    port = _StatusSerial([0x12, 0x72])
    driver = _make_driver(port)
    _prepare_flush(driver, monkeypatch)

    with pytest.raises(PrinterPaperOutError):
        driver.flush_buffer()

    assert driver.last_transport_stats["paper_out"] is True
    assert driver.last_transport_stats["strips"] == 1
