"""USB printer-class transport for the QR204 thermal printer.

When the printer's USB data port is connected, Linux exposes it through the
``usblp`` driver as ``/dev/usb/lp0``. Unlike the 9600 baud TX line, USB has
real flow control: the printer accepts roughly half a second of print data
and then makes writes wait until it has room. The host can therefore never
run far ahead of the paper, so stopping between raster strips still cancels
a receipt within about half a second.

``UsbPrinterPort`` implements the small subset of the ``serial.Serial`` API
that ``PrinterDriver`` uses, so the driver can treat both transports alike.
"""

import errno
import os
import select
import time
from typing import Optional

USB_PRINTER_DEVICE = "/dev/usb/lp0"


class UsbPrinterTimeout(OSError):
    """Raised when the printer stops accepting data (paper out, jam, unplugged).

    ``bytes_written`` is how much of the failed write the printer accepted
    before it stalled, so the caller knows where a raster command was cut.
    """

    def __init__(self, *args, bytes_written: int = 0):
        super().__init__(*args)
        self.bytes_written = bytes_written


class UsbPrinterPort:
    def __init__(
        self,
        path: str = USB_PRINTER_DEVICE,
        *,
        timeout: float = 1.0,
        write_timeout: float = 5.0,
    ):
        self.port = path
        self.timeout = timeout
        self.write_timeout = write_timeout
        self._fd: Optional[int] = os.open(path, os.O_RDWR | os.O_NONBLOCK)

    @property
    def is_open(self) -> bool:
        return self._fd is not None

    @property
    def in_waiting(self) -> int:
        return 0

    def _require_fd(self) -> int:
        if self._fd is None:
            raise OSError(errno.EBADF, "USB printer port is closed")
        return self._fd

    def write(self, data) -> int:
        """Write all of ``data``, waiting while the printer's buffer is full.

        Raises ``UsbPrinterTimeout`` if the printer accepts nothing for
        ``write_timeout`` seconds, so a stalled printer cannot hang a receipt.
        """
        fd = self._require_fd()
        view = memoryview(bytes(data))
        written = 0
        deadline = time.monotonic() + self.write_timeout
        while written < len(view):
            try:
                n = os.write(fd, view[written:])
            except BlockingIOError:
                n = 0
            except OSError as exc:
                # Keep the count of bytes already accepted (e.g. a short write
                # followed by EIO) so the caller knows where a command was cut.
                exc.bytes_written = written
                raise
            if n > 0:
                written += n
                deadline = time.monotonic() + self.write_timeout
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise UsbPrinterTimeout(
                    errno.ETIMEDOUT,
                    f"USB printer accepted no data for {self.write_timeout:.1f}s "
                    f"({written}/{len(view)} bytes written)",
                    bytes_written=written,
                )
            select.select([], [fd], [], min(remaining, 0.1))
        return written

    def read(self, size: int = 1) -> bytes:
        fd = self._require_fd()
        deadline = time.monotonic() + (self.timeout or 0)
        data = b""
        while len(data) < size:
            try:
                chunk = os.read(fd, size - len(data))
            except BlockingIOError:
                chunk = b""
            if chunk:
                data += chunk
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            select.select([fd], [], [], min(remaining, 0.05))
        return data

    def flush(self, timeout: Optional[float] = None) -> None:
        """Wait until the kernel has handed the last write to the printer.

        ``usblp`` returns from a non-blocking write while its USB transfer is
        still pending, and closing the device cancels a pending transfer. The
        device polls writable once that transfer has completed, so waiting for
        writability drains it. Raises ``UsbPrinterTimeout`` after ``timeout``
        seconds (default ``write_timeout``).
        """
        fd = self._require_fd()
        limit = self.write_timeout if timeout is None else timeout
        poller = select.poll()
        poller.register(fd, select.POLLOUT)
        events = poller.poll(max(0.0, limit) * 1000)
        mask = events[0][1] if events else 0
        if mask & (select.POLLERR | select.POLLHUP | select.POLLNVAL):
            # usblp reports a failed or disconnected device this way; it must
            # not pass for a completed transfer.
            raise OSError(errno.EIO, "USB printer reported an error or hang-up")
        if not mask & select.POLLOUT:
            raise UsbPrinterTimeout(
                errno.ETIMEDOUT,
                f"USB printer did not finish the last transfer within {limit:.1f}s",
            )

    def same_device(self, path: str) -> bool:
        """True if ``path`` is still the device node this handle was opened on.

        A printer unplugged and replugged between checks gets a new node at the
        same path; the old descriptor is dead even though the path exists.
        """
        if self._fd is None:
            return False
        try:
            opened, current = os.fstat(self._fd), os.stat(path)
        except OSError:
            return False
        return (opened.st_dev, opened.st_ino, opened.st_rdev) == (
            current.st_dev, current.st_ino, current.st_rdev
        )

    def reset_input_buffer(self) -> None:
        """Discard any unread status replies so the next read is fresh."""
        fd = self._require_fd()
        try:
            while os.read(fd, 64):
                pass
        except (BlockingIOError, OSError):
            pass

    def reset_output_buffer(self) -> None:
        return None

    def close(self) -> None:
        fd, self._fd = self._fd, None
        if fd is not None:
            os.close(fd)
