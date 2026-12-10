"""Receipt previews for the settings editor.

A preview runs a module through the real print code into a printer that keeps the bitmap
instead of sending it. While a preview runs, its thread can't open network connections and
can't save state, so:

- online modules fall back to their last good result (or their offline notice), and a
  preview never waits on the internet;
- previews don't use up "don't repeat" picks, links pages or other saved state.

Interactive modules (Adventure) aren't previewed: running one takes over the dial.
"""

from __future__ import annotations

import contextvars
import io
import logging
import socket
import threading
from contextlib import contextmanager
from typing import Callable, Optional

from app.config import PRINTER_WIDTH
from app.drivers.printer_serial import PrinterDriver as SerialPrinterDriver

logger = logging.getLogger(__name__)

_active = contextvars.ContextVar("receipt_preview_active", default=False)
_render_lock = threading.Lock()  # one preview at a time; the Pi Zero has one core to spare


def is_active() -> bool:
    """True while the current thread is rendering a preview."""
    return _active.get()


class OfflineInPreview(OSError):
    """Raised for any network connection attempted while rendering a preview."""


def _install_network_guard() -> None:
    """Make socket connections fail inside previews. Everywhere else they work as usual."""
    if getattr(socket, "_pc1_preview_guard", False):
        return

    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex
    original_getaddrinfo = socket.getaddrinfo

    def connect(self, address):
        if _active.get():
            raise OfflineInPreview("No network while rendering a preview")
        return original_connect(self, address)

    def connect_ex(self, address):
        if _active.get():
            raise OfflineInPreview("No network while rendering a preview")
        return original_connect_ex(self, address)

    def getaddrinfo(*args, **kwargs):
        if _active.get():
            raise OfflineInPreview("No network while rendering a preview")
        return original_getaddrinfo(*args, **kwargs)

    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    socket.getaddrinfo = getaddrinfo
    socket._pc1_preview_guard = True


@contextmanager
def preview_context():
    """Run the body as a preview: no network, no saved state."""
    _install_network_guard()
    token = _active.set(True)
    try:
        yield
    finally:
        _active.reset(token)


class CapturePrinter(SerialPrinterDriver):
    """The real printer driver, keeping the finished bitmap instead of sending it."""

    def __init__(self, width: int = PRINTER_WIDTH):
        super().__init__(width=width, init_serial=False)
        self.captured_bitmaps = []

    def _send_bitmap(self, img):  # type: ignore[override]
        if img is not None:
            self.captured_bitmaps.append(img.copy())
        return {}

    def wait_for_idle(self, *args, **kwargs):
        return

    def blip(self):
        return

    def feed_direct(self, lines: int = 3):
        return

    def clear_hardware_buffer(self):
        self.print_buffer.clear()
        self.lines_printed = 0
        self.max_lines = 0
        self._max_lines_hit = False


def render_png(run: Callable[[SerialPrinterDriver], object], *, max_lines: int = 0) -> Optional[bytes]:
    """Run ``run(printer)`` as a preview and return the receipt as a PNG, top first.

    Returns None when nothing was printed.
    """
    with _render_lock, preview_context():
        printer = CapturePrinter()
        printer.reset_buffer(max_lines)
        run(printer)
        printer.flush_buffer()
        if not printer.captured_bitmaps:
            return None
        # The driver sends bitmaps upside down (paper comes out bottom first).
        image = printer.captured_bitmaps[-1].rotate(180).convert("1")
        out = io.BytesIO()
        image.save(out, format="PNG", optimize=True)
        return out.getvalue()
