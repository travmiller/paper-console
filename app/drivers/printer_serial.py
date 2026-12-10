import math
import errno
import json
import os
import platform
import random
import threading
import time
import logging
from datetime import datetime, date, timezone
from pathlib import Path
from typing import List, Optional, Any

import serial
from PIL import Image, ImageDraw, ImageFont, ImageOps
import app.config
import app.selection_mode
from app.drivers.printer_usb import USB_PRINTER_DEVICE, UsbPrinterPort, UsbPrinterTimeout
from app.glyphs import printable_text

try:
    from app.drivers.gpio_ioctl import GpioChip, GPIOHANDLE_REQUEST_INPUT
except Exception:  # pragma: no cover - non-Pi environments
    GpioChip = None
    GPIOHANDLE_REQUEST_INPUT = 0

logger = logging.getLogger(__name__)


class PrinterTransportError(RuntimeError):
    """Raised when a receipt cannot be transmitted completely."""

    def __init__(self, message: str, *, bytes_written: int = 0):
        super().__init__(message)
        self.bytes_written = max(0, int(bytes_written))


class PrinterPaperOutError(PrinterTransportError):
    """Raised when a receipt was not printed (or not finished) for lack of paper."""


class PrinterDriver:
    """
    Real hardware driver for thermal receipt printer (QR204/CSN-A2).
    Uses serial communication via GPIO pins or USB-to-serial adapters.
    """

    # Maximum buffer size to prevent memory issues (roughly 1000 lines)
    MAX_BUFFER_SIZE = 1000

    # Printer physical specs
    PRINTER_DPI = 203  # dots per inch
    PRINTER_WIDTH_DOTS = 384  # 58mm paper at 203 DPI

    # Fixed typography and spacing constants (pixels)
    FONT_SIZE = 18  # Base font size for body text (increased for better readability)
    LINE_HEIGHT = 22  # Font size + line spacing (adjusted for larger font)
    SPACING_SMALL = 4  # Tight spacing (after inline elements)
    SPACING_MEDIUM = 8  # Standard spacing (between content blocks)
    SPACING_LARGE = 16  # Section spacing (between modules)
    BUSY_PIN_GPIO = 18  # Printer DTR line from the wiring table

    # QR204 transport framing. Each strip is its own GS v 0 command, but the
    # strips are transmitted continuously as one logical receipt. NUL is
    # ignored by the printer in command mode; guard NULs can therefore replace
    # a few missing raster payload bytes without shifting the next command.
    RASTER_STRIP_ROWS = 24
    RASTER_GUARD_BYTES = 4
    SERIAL_WRITE_CHUNK_BYTES = 128

    # DTR is useful when it asserts, but the deployed wiring does not make it a
    # reliable prerequisite for progress. Wait for a stable assertion, then
    # stop consulting it for the current receipt if it remains high too long.
    BUSY_PIN_DEBOUNCE_SECONDS = 0.01
    BUSY_PIN_POLL_SECONDS = 0.005
    BUSY_PIN_WAIT_TIMEOUT = 15.0

    # Print darkness presets: ESC 7 (max heating dots, heat time in 10 us,
    # heat interval in 10 us) plus DC2 # (density, break time). "normal" is
    # the printer's factory setting, restored with ESC @. Longer heat time
    # gives darker dots; hardware tests showed no change in print speed.
    PRINT_DARKNESS_PRESETS = {
        "normal": None,
        "dark": (11, 120, 40, (2 << 5) | 10),
        "darker": (11, 180, 40, (2 << 5) | 31),
    }

    # Over USB the printer blocks writes while its buffer is full. A write that
    # makes no progress for this long means it has stopped (paper out, jam).
    USB_WRITE_TIMEOUT = 10.0
    # While a USB write is known to be stuck, later writes first check for
    # room this long instead of each waiting the full write timeout.
    USB_STALL_PROBE_SECONDS = 0.5
    # After USB fails to open or initialise, wait this long before retrying.
    USB_RETRY_BACKOFF_SECONDS = 30.0
    # Drain a freshly opened USB printer for at most this long before use.
    USB_INIT_DRAIN_SECONDS = 2.0

    INCIDENT_LOG_MAX_BYTES = 256 * 1024

    def __init__(
        self,
        width: int = 42,  # Characters per line
        port: Optional[str] = None,
        baudrate: int = 9600,  # QR204 only supports 9600
        init_serial: bool = True,
        use_usb: Optional[bool] = None,
        allow_serial: bool = True,
    ):
        self.width = width
        self.ser = None
        self.port = port
        self.baudrate = baudrate
        self.last_init_error = None
        self._io_lock = threading.RLock()
        self._incident_lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._busy_chip = None
        self._busy_handle = None
        self.last_transport_stats = {}
        # Buffer for print operations (prints are always inverted/reversed)
        # Each item is a tuple: ('text', line) or ('feed', count) or ('qr', data).
        self.print_buffer = []
        # Line tracking for max print length
        self.lines_printed = 0
        self.max_lines = 0  # 0 = no limit, set by reset_buffer
        self._max_lines_hit = False  # Flag set when max lines exceeded during flush

        # Cutter feed space in dots (24 dots ~= 1 line).
        # Applied as an explicit post-print feed command for reliability.
        self.cutter_feed_dots = app.config.DEFAULT_CUTTER_FEED_LINES * 24

        # Font settings (fixed values)
        self.font_size = self.FONT_SIZE
        self.line_spacing = self.LINE_HEIGHT - self.FONT_SIZE
        self.line_height = self.LINE_HEIGHT

        # Load font family for styled text
        self._fonts = self._load_font_family()

        # An explicit serial port means the caller wants that port.
        if use_usb is None:
            use_usb = port is None and platform.system() == "Linux"

        # Auto-detect serial port if not specified
        if port is None:
            if platform.system() == "Linux":
                # Try GPIO serial first (primary interface)
                possible_ports = [
                    "/dev/serial0",  # GPIO serial - needs console disabled
                    "/dev/ttyUSB0",
                    "/dev/ttyUSB1",
                    "/dev/ttyACM0",
                    "/dev/ttyACM1",
                ]
                # Use the first one that exists
                for p in possible_ports:
                    if os.path.exists(p):
                        port = p
                        break
                if not port:
                    port = "/dev/serial0"  # Default for GPIO serial
            elif platform.system() == "Windows":
                # Windows COM ports
                possible_ports = [f"COM{i}" for i in range(1, 10)]
                port = possible_ports[0]
            else:
                possible_ports = ["/dev/tty.usbserial", "/dev/ttyUSB0"]
                port = possible_ports[0]

        self.port = port
        self.serial_port = port
        self.transport = "serial"
        self._use_usb = bool(use_usb)
        self._allow_serial = allow_serial
        self._transport_failed = False
        self._auto_reconnect = init_serial
        self._closing = False
        # Cached result of the last paper query. The status endpoint reports it
        # without talking to the printer.
        self.paper_out = False
        # A serial line with RX not wired never answers; stop asking after that.
        self._paper_query_disabled = False
        # Bytes still owed to a raster command that was cut off mid-write.
        self._resync_bytes = 0
        self._applied_darkness = "normal"
        self._paper_answered = False
        self._paper_skips = 0
        self._usb_stalled = False
        self._usb_retry_after = 0.0
        self._last_usb_error = None

        if not init_serial:
            return

        self._connect()

    def _connect(self) -> bool:
        """Open the best available transport: USB first, then serial.

        USB has real flow control and is far faster than the 9600 baud TX
        line, which stays the fallback for units wired only through GPIO.
        """
        self._transport_failed = False
        if self._use_usb and self._open_usb_port():
            return True
        if not self._allow_serial:
            return False
        return self._open_serial_port()

    def _open_serial_port(self) -> bool:
        port = self.serial_port
        self.port = port
        self.transport = "serial"
        try:
            self.ser = serial.Serial(
                port=port,
                baudrate=self.baudrate,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=1,
                write_timeout=5,
            )

            if self.ser.in_waiting:
                self.ser.reset_input_buffer()
            self.ser.reset_output_buffer()

            time.sleep(0.5)
            if not self._busy_handle:
                self._initialize_busy_pin()
            self._initialize_printer()
            self._reset_paper_query_state()
            return True

        except serial.SerialException as e:
            self.ser = None
            # The background worker retries a missing port; warn once per error.
            log = logger.debug if self.last_init_error == str(e) else logger.warning
            self.last_init_error = str(e)
            log(
                "Printer serial initialization failed on port %s: %s",
                self.port,
                e,
            )
            return False

    def _open_usb_port(self) -> bool:
        """Switch to the USB printer device if present. Returns True on success.

        The current transport stays in place until the USB printer has been
        initialised and drained, so a device that cannot be opened, or that
        disappears while it is set up, never replaces a working connection.
        After a failure, USB is not retried for USB_RETRY_BACKOFF_SECONDS.
        """
        if not os.path.exists(USB_PRINTER_DEVICE):
            return False
        if time.monotonic() < getattr(self, "_usb_retry_after", 0.0):
            return False
        try:
            usb_port = UsbPrinterPort(
                USB_PRINTER_DEVICE, timeout=1.0, write_timeout=self.USB_WRITE_TIMEOUT
            )
        except OSError as e:
            self._usb_failed(f"could not be opened ({e})")
            return False
        with self._io_lock:
            if self._closing:
                usb_port.close()
                return False
            previous = (self.ser, self.port, self.transport, self._transport_failed)
            previous_state = (self._applied_darkness, self._usb_stalled, self._resync_bytes)
            self.ser = usb_port
            self.port = USB_PRINTER_DEVICE
            self.transport = "usb"
            self._transport_failed = False
            self._usb_stalled = False
            try:
                self._initialize_printer(strict=True)
                self._drain(timeout=self.USB_INIT_DRAIN_SECONDS)
            except Exception as exc:
                self.ser, self.port, self.transport, self._transport_failed = previous
                self._applied_darkness, self._usb_stalled, self._resync_bytes = previous_state
                try:
                    usb_port.close()
                except Exception:
                    pass
                self._usb_failed(
                    f"could not be initialised ({exc}); keeping "
                    f"{self.transport if self.ser is not None else 'no transport'}"
                )
                return False
            self._reset_paper_query_state()
        self._last_usb_error = None
        self._usb_retry_after = 0.0
        logger.info("Printer connected over USB at %s", USB_PRINTER_DEVICE)
        return True

    def _usb_failed(self, reason: str) -> None:
        """Back off USB retries; warn once per distinct failure."""
        self._usb_retry_after = time.monotonic() + self.USB_RETRY_BACKOFF_SECONDS
        log = logger.debug if getattr(self, "_last_usb_error", None) == reason else logger.warning
        self._last_usb_error = reason
        log("USB printer %s %s", USB_PRINTER_DEVICE, reason)

    def _reset_paper_query_state(self) -> None:
        """A new connection may answer paper queries even if the last did not."""
        self._paper_query_disabled = False
        self._paper_answered = False
        self._paper_skips = 0

    def _close_transport(self):
        ser, self.ser = self.ser, None
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass

    # Errors that mean the USB printer device has gone away (unplugged or
    # power-cycled). A write timeout is not one of them: that is a printer
    # that stopped accepting data, such as when it runs out of paper.
    _USB_GONE_ERRNOS = {
        errno.ENODEV, errno.EIO, errno.ENXIO, errno.EBADF, errno.EPIPE, errno.ESHUTDOWN,
    }

    def _refresh_transport(self):
        """Reconnect at the start of a print job if the transport has changed.

        Covers a printer that was power-cycled or unplugged (its USB handle is
        dead), one that was switched on after the Pi (still on serial although
        USB is now available), and a serial port that failed to open.
        Receipts are never retried: a partly sent receipt is not resent.
        """
        if not getattr(self, "_auto_reconnect", False):
            return
        with self._io_lock:
            # Re-check under the lock: close() may have run while we waited.
            if self._closing or not self._auto_reconnect:
                return
            usb_present = self._use_usb and os.path.exists(USB_PRINTER_DEVICE)
            if self._is_usb:
                if self._usb_handle_current():
                    return
                # The background worker lands here every few seconds while the
                # printer stays unplugged; only log the transition.
                lost = self.ser is not None
                if lost:
                    logger.warning("USB printer connection lost; reconnecting")
                    self._close_transport()
                if self._connect():
                    logger.warning("Printer reconnected over %s", self.transport)
                elif lost:
                    logger.warning("Printer could not be reconnected")
                return

            if usb_present:
                serial_port = self.ser
                if self._open_usb_port():
                    if serial_port is not None:
                        try:
                            serial_port.close()
                        except Exception:
                            pass
                    logger.warning("USB printer appeared; switched from serial to USB")
                    return

            if self._allow_serial and not (self.ser and self.ser.is_open):
                self._open_serial_port()

    def maintain_transport(self) -> None:
        """Background upkeep between jobs: notice hot-plug and paper reloads.

        Never waits behind a receipt: if a job holds the I/O lock, this returns
        at once and the job refreshes the transport itself. Called from a
        worker thread, never from the event loop or the status endpoint.
        """
        if self._closing or not getattr(self, "_auto_reconnect", False):
            return
        if not self._io_lock.acquire(blocking=False):
            return
        try:
            self._refresh_transport()
            # Clear a cached paper-out once the roll has been reloaded, so the
            # status endpoint stops reporting it without a print attempt.
            if self.paper_out and self.is_available():
                self.check_paper()
        finally:
            self._io_lock.release()

    @property
    def _is_usb(self) -> bool:
        return getattr(self, "transport", "serial") == "usb"

    @property
    def transport_name(self) -> str:
        return getattr(self, "transport", "serial")

    def is_available(self) -> bool:
        """Return True if the printer transport is initialized and open.

        Only looks at local state and, for USB, whether the device node still
        exists. It never sends anything to the printer.
        """
        if not (self.ser and self.ser.is_open):
            return False
        if self._is_usb:
            return self._usb_handle_current()
        return True

    def _usb_handle_current(self) -> bool:
        """Local checks only: the handle is open, not failed, and still refers
        to the device node at USB_PRINTER_DEVICE (not a replugged one)."""
        ser = self.ser
        if ser is None or not ser.is_open or self._transport_failed:
            return False
        if not os.path.exists(USB_PRINTER_DEVICE):
            return False
        same_device = getattr(ser, "same_device", None)
        return same_device(USB_PRINTER_DEVICE) if callable(same_device) else True

    def _initialize_busy_pin(self):
        """Open the printer DTR/busy GPIO line if it is available on this device."""
        if GpioChip is None or not os.path.exists("/dev/gpiochip0"):
            return

        try:
            self._busy_chip = GpioChip("/dev/gpiochip0")
            self._busy_handle = self._busy_chip.request_lines(
                [self.BUSY_PIN_GPIO],
                GPIOHANDLE_REQUEST_INPUT,
                label="printer_busy",
            )
        except Exception:
            self._busy_handle = None
            if self._busy_chip:
                try:
                    self._busy_chip.close()
                except Exception:
                    pass
                self._busy_chip = None
            logger.debug("Printer busy pin initialization failed", exc_info=True)

    def _read_busy_pin(self) -> Optional[int]:
        """Return the raw GPIO level of the printer DTR/busy line, if available."""
        if not self._busy_handle:
            return None
        try:
            return int(self._busy_handle.get_values()[0])
        except Exception:
            logger.debug("Printer busy pin read failed", exc_info=True)
            return None

    def _load_font_family(self) -> dict:
        """Load the IBM Plex Sans family the receipts print in, at several weights.

        Font files live in web/public/fonts/IBM_Plex_Sans/static/ (copied to web/dist).
        Medium is the base weight; IBM Plex Sans Regular prints one-dot strokes at 203 dpi
        that read as faded, so it isn't used. SemiBold and Bold are for headings.
        """
        # Get the project root directory (parent of app/)
        app_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        project_root = os.path.dirname(app_dir)

        fonts = {}

        font_variants = {
            "regular": "IBMPlexSans-Medium.ttf",  # Medium as base weight
            "bold": "IBMPlexSans-Bold.ttf",  # Bold for headings
            "medium": "IBMPlexSans-Medium.ttf",
            "light": "IBMPlexSans-Medium.ttf",  # Captions: Medium too; Regular prints faded at 203 dpi
            "semibold": "IBMPlexSans-SemiBold.ttf",  # SemiBold for headings
            "italic": "IBMPlexSans-MediumItalic.ttf",  # Italic for emphasis
        }

        # Base paths to search
        base_paths = [
            os.path.join(project_root, "web/public/fonts/IBM_Plex_Sans/static"),
            os.path.join(project_root, "web/dist/fonts/IBM_Plex_Sans/static"),
            os.path.join(project_root, "fonts/IBM_Plex_Sans"),  # Alternative location
        ]

        # Load each variant at different sizes
        # Size jumps: +6 for headers, -4 for captions (visible hierarchy)
        for variant_name, filename in font_variants.items():
            font_loaded = False
            for base_path in base_paths:
                font_path = os.path.join(base_path, filename)
                if os.path.exists(font_path):
                    try:
                        # Load at regular size
                        fonts[variant_name] = ImageFont.truetype(
                            font_path, self.font_size
                        )
                        # Load at header size (6px larger for clear hierarchy)
                        fonts[f"{variant_name}_lg"] = ImageFont.truetype(
                            font_path, self.font_size + 6
                        )
                        # Load at small/caption size (3px smaller, but minimum 14px for readability)
                        fonts[f"{variant_name}_sm"] = ImageFont.truetype(
                            font_path, max(14, self.font_size - 3)
                        )
                        font_loaded = True
                        break
                    except Exception:
                        continue

            # Fallback for semibold if SemiBold not found
            if variant_name == "semibold" and not font_loaded:
                # Try using Bold as fallback (heavier than Medium)
                if "bold" in fonts:
                    fonts["semibold"] = fonts["bold"]
                    fonts["semibold_lg"] = fonts.get("bold_lg", fonts["bold"])
                    fonts["semibold_sm"] = fonts.get("bold_sm", fonts["bold"])
                elif "medium" in fonts:
                    fonts["semibold"] = fonts["medium"]
                    fonts["semibold_lg"] = fonts.get("medium_lg", fonts["medium"])
                    fonts["semibold_sm"] = fonts.get("medium_sm", fonts["medium"])

        # Fallback to system fonts if IBM Plex Sans not found
        if "regular" not in fonts:
            # Try common system font locations for IBM Plex Sans
            # Prefer Medium as base weight
            system_font_paths = [
                # Linux - try Medium first
                "/usr/share/fonts/truetype/ibm-plex/IBMPlexSans-Medium.ttf",
                "/usr/share/fonts/TTF/IBMPlexSans-Medium.ttf",
                "~/.fonts/IBMPlexSans-Medium.ttf",
                # Windows - try Medium first
                "C:/Windows/Fonts/IBMPlexSans-Medium.ttf",
                # Fallback to Regular if Medium not found
                "/usr/share/fonts/truetype/ibm-plex/IBMPlexSans-Regular.ttf",
                "/usr/share/fonts/TTF/IBMPlexSans-Regular.ttf",
                "~/.fonts/IBMPlexSans-Regular.ttf",
                "C:/Windows/Fonts/IBMPlexSans-Regular.ttf",
                "C:/Windows/Fonts/ibmplexsans.ttf",
                # macOS
                "~/Library/Fonts/IBMPlexSans-Medium.ttf",
                "/Library/Fonts/IBMPlexSans-Medium.ttf",
                "~/Library/Fonts/IBMPlexSans-Regular.ttf",
                "/Library/Fonts/IBMPlexSans-Regular.ttf",
            ]
            for path in system_font_paths:
                expanded_path = os.path.expanduser(path)
                if os.path.exists(expanded_path):
                    try:
                        fonts["regular"] = ImageFont.truetype(
                            expanded_path, self.font_size
                        )
                        # Try to find Bold and SemiBold variants for headings
                        bold_path = expanded_path.replace("Regular", "Bold").replace(
                            "Medium", "Bold"
                        )
                        semibold_path = expanded_path.replace(
                            "Regular", "SemiBold"
                        ).replace("Medium", "SemiBold")
                        fonts["bold"] = (
                            ImageFont.truetype(bold_path, self.font_size)
                            if os.path.exists(bold_path)
                            else fonts["regular"]
                        )
                        fonts["semibold"] = (
                            ImageFont.truetype(semibold_path, self.font_size)
                            if os.path.exists(semibold_path)
                            else fonts["bold"]
                        )
                        fonts["regular_lg"] = ImageFont.truetype(
                            expanded_path, self.font_size + 6
                        )
                        fonts["regular_sm"] = ImageFont.truetype(
                            expanded_path, max(14, self.font_size - 3)
                        )
                        break
                    except Exception:
                        continue

            # If still not found, try generic sans fonts
            if "regular" not in fonts:
                fallback_paths = [
                    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
                    "C:/Windows/Fonts/segoeui.ttf",
                    "C:/Windows/Fonts/arial.ttf",
                ]
            for path in fallback_paths:
                if os.path.exists(path):
                    try:
                        fonts["regular"] = ImageFont.truetype(path, self.font_size)
                        fonts["bold"] = fonts["regular"]  # No bold variant
                        fonts["regular_lg"] = ImageFont.truetype(
                            path, self.font_size + 6
                        )
                        fonts["regular_sm"] = ImageFont.truetype(
                            path, max(14, self.font_size - 3)
                        )
                        break
                    except Exception:
                        continue

        # Ultimate fallback
        if "regular" not in fonts:
            try:
                default_font = ImageFont.load_default()
                fonts["regular"] = default_font
                fonts["bold"] = default_font
            except Exception:
                pass

        return fonts

    def _get_font(self, style: str = "regular") -> ImageFont.FreeTypeFont:
        """Get a font by style name."""
        return self._fonts.get(style, self._fonts.get("regular"))

    def _wrap_text_by_width(
        self, text: str, font: ImageFont.FreeTypeFont, max_width_pixels: int
    ) -> List[str]:
        """Wrap text to fit within max_width_pixels using font metrics.

        Args:
            text: Text to wrap
            font: PIL ImageFont to measure text width
            max_width_pixels: Maximum width in pixels (accounting for margins)

        Returns:
            List of wrapped lines
        """
        if not text:
            return []

        # Account for left margin (2px) and right margin (2px)
        available_width = max_width_pixels - 4

        lines = []
        words = text.split()
        current_line = ""

        for word in words:
            # Test if adding this word fits
            test_line = current_line + (" " if current_line else "") + word

            # Measure text width using font metrics
            if font:
                try:
                    # Use getbbox for accurate measurement (PIL 8.0+)
                    bbox = font.getbbox(test_line)
                    text_width = bbox[2] - bbox[0] if bbox else 0
                except AttributeError:
                    # Fallback for older PIL versions
                    try:
                        text_width = font.getlength(test_line)
                    except AttributeError:
                        # Ultimate fallback: estimate based on character count
                        text_width = (
                            len(test_line)
                            * (font.size if hasattr(font, "size") else self.font_size)
                            * 0.6
                        )
            else:
                # No font: estimate based on character count
                text_width = len(test_line) * self.font_size * 0.6

            if text_width <= available_width:
                current_line = test_line
            else:
                # Current line is full, start new line
                if current_line:
                    lines.append(current_line)

                # Measure word width to decide if we need to break it
                if font:
                    try:
                        bbox = font.getbbox(word)
                        word_width = bbox[2] - bbox[0] if bbox else 0
                    except AttributeError:
                        try:
                            word_width = font.getlength(word)
                        except AttributeError:
                            word_width = (
                                len(word)
                                * (
                                    font.size
                                    if hasattr(font, "size")
                                    else self.font_size
                                )
                                * 0.6
                            )
                else:
                    word_width = len(word) * self.font_size * 0.6

                # Only break words if they're longer than a full line (like URLs)
                if word_width > available_width:
                    # Word is too long for even a single line, break it character by character
                    current_word = ""
                    for char in word:
                        test_char = current_word + char
                        if font:
                            try:
                                bbox = font.getbbox(test_char)
                                char_width = bbox[2] - bbox[0] if bbox else 0
                            except AttributeError:
                                try:
                                    char_width = font.getlength(test_char)
                                except AttributeError:
                                    char_width = (
                                        len(test_char)
                                        * (
                                            font.size
                                            if hasattr(font, "size")
                                            else self.font_size
                                        )
                                        * 0.6
                                    )
                        else:
                            char_width = len(test_char) * self.font_size * 0.6

                        if char_width <= available_width:
                            current_word = test_char
                        else:
                            if current_word:
                                lines.append(current_word)
                            current_word = char
                    current_line = current_word
                else:
                    # Word fits on a line (even if slightly over), put it on its own line
                    current_line = word

        if current_line:
            lines.append(current_line)

        return lines if lines else [""]



    def _get_line_height_for_style(self, style: str) -> int:
        """Get the line height for a given font style."""
        font = self._get_font(style)
        if font and hasattr(font, "size"):
            return font.size + self.line_spacing
        # Estimate based on style name
        if "_lg" in style:
            return self.font_size + 6 + self.line_spacing
        elif "_sm" in style:
            return max(14, self.font_size - 3) + self.line_spacing
        return self.line_height

    def _get_left_margin(self) -> int:
        """Get the left margin, which increases when in selection mode."""
        if app.selection_mode.is_selection_mode_active():
            # 2px dashed line + 6px gap + 2px standard margin
            return 10
        return 2

    def _get_content_width(self) -> int:
        """Get the available width for content."""
        # Total width - left margin - right margin (2px)
        return self.PRINTER_WIDTH_DOTS - self._get_left_margin() - 2

    def _render_op(self, img: Image.Image, draw: ImageDraw.Draw, y: int, op_type: str, op_data: Any, dry_run: bool = False) -> tuple[int, int]:
        """Render a single operation or calculate its dimensions.
        
        Returns:
            tuple: (content_height, spacing_after)
        """
        if op_type == "styled":
            return self._render_op_styled(draw, y, op_data, dry_run)
        elif op_type == "text":
            return self._render_op_text_legacy(draw, y, op_data, dry_run)
        elif op_type == "box":
            return self._render_op_box(img, draw, y, op_data, dry_run)
        elif op_type == "icon":
            return self._render_op_icon(draw, y, op_data, dry_run)
        elif op_type == "image":
            return self._render_op_image(img, y, op_data, dry_run)
        elif op_type == "article_block":
            return self._render_op_article_block(img, draw, y, op_data, dry_run)
        elif op_type == "qr":
            return self._render_op_qr(img, y, op_data, dry_run)
        elif op_type == "feed":
            return (op_data * self.SPACING_LARGE, 0)
        elif op_type == "space":
            return (max(0, int(op_data)), 0)
        elif op_type == "list_item":
            return self._render_op_list_item(draw, y, op_data, dry_run)
        elif op_type == "quote":
            return self._render_op_quote(draw, y, op_data, dry_run)
        elif op_type == "block":
            return self._render_op_block(img, y, op_data, dry_run)
        
        return (0, 0)

    def _render_op_block(self, img: Image.Image, y: int, op_data: dict, dry_run: bool) -> tuple[int, int]:
        """A drawn block from ``app.receipt``: drawn once at the content width and
        placed at the left margin with no extra space around it."""
        width = self._get_content_width()
        block = op_data.get("image")
        if block is None or op_data.get("width") != width:
            try:
                block = op_data["render"](width)
            except Exception as exc:  # A broken block must not lose the whole receipt.
                logger.warning("Receipt block failed to draw: %s", exc)
                block = None
            op_data["image"] = block
            op_data["width"] = width
        if block is None:
            return (0, 0)
        if not dry_run and img is not None:
            if block.mode != "1":
                block = block.convert("1")
            img.paste(block, (self._get_left_margin(), y))
        return (block.height, int(op_data.get("space_after", 0)))

    def _render_op_styled(self, draw: ImageDraw.Draw, y: int, op_data: dict, dry_run: bool) -> tuple[int, int]:
        clean_text = self._sanitize_text(op_data["text"])
        style = op_data.get("style", "regular")
        font = self._get_font(style)
        line_height = self._get_line_height_for_style(style)
        
        current_height = 0
        
        paragraphs = clean_text.split("\n")
        content_width = self._get_content_width()
        left_margin = self._get_left_margin()

        for paragraph in paragraphs:
            if not paragraph.strip():
                current_height += line_height
            else:
                wrapped_lines = self._wrap_text_by_width(paragraph, font, content_width)
                for line in wrapped_lines:
                    if not dry_run and draw:
                        if font:
                            draw.text((left_margin, y + current_height), line, font=font, fill=0)
                        else:
                            draw.text((left_margin, y + current_height), line, fill=0)
                    current_height += line_height
        
        return (current_height, 0)

    # List items: each nesting level indents by this much, and the marker
    # column (bullet, checkbox or number) is at least this wide.
    LIST_INDENT_DOTS = 18
    LIST_MARKER_DOTS = 24
    LIST_NUMBER_GAP = 8
    CHECKBOX_DOTS = 14

    def _render_op_list_item(self, draw: ImageDraw.Draw, y: int, op_data: dict, dry_run: bool) -> tuple[int, int]:
        """A list item with a hanging indent: the marker sits left of the
        first line and wrapped lines line up under the text, not the marker."""
        text = self._sanitize_text(op_data.get("text", ""))
        marker = op_data.get("marker", "bullet")
        style = op_data.get("style", "regular")
        font = self._get_font(style)
        line_height = self._get_line_height_for_style(style)
        left = self._get_left_margin() + self.LIST_INDENT_DOTS * max(0, int(op_data.get("level", 0)))

        label = ""
        marker_width = self.LIST_MARKER_DOTS
        if marker == "number":
            label = self._sanitize_text(str(op_data.get("label", "")))
            if font and label:
                # Room for two digits, so 9 and 10 share a column; numbers are right-aligned
                # in it, in bold, with a clear gap before the text.
                number_font = self._get_font("bold") or font
                widest = "00" + label.lstrip("0123456789")
                marker_width = max(
                    marker_width,
                    int(number_font.getlength(widest)) + self.LIST_NUMBER_GAP,
                    int(number_font.getlength(label)) + self.LIST_NUMBER_GAP,
                )
        text_x = left + marker_width
        # _wrap_text_by_width keeps 4 dots for margins; give the text the rest.
        wrap_width = self.PRINTER_WIDTH_DOTS - text_x + 2
        lines = self._wrap_text_by_width(text, font, wrap_width) or [""]

        if not dry_run and draw:
            size = getattr(font, "size", self.font_size)
            # Centre markers on the lowercase x-height of the first line.
            mid_y = y + int(size * 0.62)
            if marker == "checkbox":
                box = self.CHECKBOX_DOTS
                top = mid_y - box // 2
                draw.rectangle([left + 1, top, left + box, top + box], fill=0)
                draw.rectangle([left + 3, top + 2, left + box - 2, top + box - 2], fill=1)
                if op_data.get("checked"):
                    draw.line(
                        [(left + 4, top + box // 2), (left + box // 2, top + box - 4), (left + box - 2, top + 2)],
                        fill=0,
                        width=3,
                    )
            elif marker == "number":
                number_font = self._get_font("bold") or font
                right = text_x - self.LIST_NUMBER_GAP
                draw.text((round(right - number_font.getlength(label)), y), label, font=number_font, fill=0)
            else:
                r = 3
                cx = left + 5
                draw.ellipse([cx - r, mid_y - r, cx + r, mid_y + r], fill=0)

            for index, line in enumerate(lines):
                draw.text((text_x, y + index * line_height), line, font=font, fill=0)

        spacing = self.SPACING_SMALL if marker == "checkbox" else 0
        return (len(lines) * line_height, spacing)

    def _render_op_quote(self, draw: ImageDraw.Draw, y: int, op_data: dict, dry_run: bool) -> tuple[int, int]:
        """Quoted text, indented beside a solid bar."""
        text = self._sanitize_text(op_data.get("text", ""))
        font = self._get_font("italic")
        line_height = self._get_line_height_for_style("italic")
        left = self._get_left_margin()
        text_x = left + 12
        lines = []
        for paragraph in text.split("\n"):
            lines.extend(self._wrap_text_by_width(paragraph, font, self.PRINTER_WIDTH_DOTS - text_x + 2) or [""])
        height = len(lines) * line_height
        if not dry_run and draw:
            draw.rectangle([left, y + 2, left + 3, y + height - 2], fill=0)
            for index, line in enumerate(lines):
                draw.text((text_x, y + index * line_height), line, font=font, fill=0)
        return (height, self.SPACING_SMALL)

    def _render_op_text_legacy(self, draw: ImageDraw.Draw, y: int, op_data: str, dry_run: bool) -> tuple[int, int]:
        clean_text = self._sanitize_text(op_data)
        font = self._get_font("regular")
        current_height = 0
        
        paragraphs = clean_text.split("\n")
        content_width = self._get_content_width()
        left_margin = self._get_left_margin()

        for paragraph in paragraphs:
            if not paragraph.strip():
                current_height += self.line_height
                if not dry_run:
                    self.lines_printed += 1
            else:
                wrapped_lines = self._wrap_text_by_width(paragraph, font, content_width)
                for line in wrapped_lines:
                    if not dry_run and draw:
                        if font:
                            draw.text((left_margin, y + current_height), line, font=font, fill=0)
                        else:
                            draw.text((left_margin, y + current_height), line, fill=0)
                    current_height += self.line_height
                    if not dry_run:
                        self.lines_printed += 1
        
        return (current_height, 0)

    def _render_op_box(self, img: Image.Image, draw: ImageDraw.Draw, y: int, op_data: dict, dry_run: bool) -> tuple[int, int]:
        text = self._sanitize_text(op_data.get("text", ""))
        style = op_data.get("style", "bold_lg")
        padding = op_data.get("padding", self.SPACING_MEDIUM)
        border = op_data.get("border", 2)
        icon_type = op_data.get("icon")
        icon_size = op_data.get("icon_size", 24) if icon_type else 0
        font = self._get_font(style)
        text_height = self._get_line_height_for_style(style)

        content_width = self._get_content_width()
        left_margin = self._get_left_margin()
        
        # Adjust box width to fit within content area
        # Box uses SPACING_SMALL as right margin relative to content width? 
        # Original: box_width = self.PRINTER_WIDTH_DOTS - self.SPACING_SMALL
        # This implies a right margin of SPACING_SMALL (4px)
        # So we should use content_width - (SPACING_SMALL - 2)? 
        # If content_width accounts for right margin of 2px.
        # Let's keep the box width relative to content width.
        box_width = content_width - (self.SPACING_SMALL - 2)
        
        box_height = max(text_height, icon_size) + (padding * 2) + (border * 2)
        
        if not dry_run and draw:
            box_x = left_margin
            box_y = y + 2
            
            # Draw outer rectangle (black border)
            draw.rectangle(
                [box_x, box_y, box_x + box_width, box_y + box_height], fill=0
            )
            # Draw inner rectangle (white) - creates border effect
            draw.rectangle(
                [
                    box_x + border,
                    box_y + border,
                    box_x + box_width - border,
                    box_y + box_height - border,
                ],
                fill=1,
            )

            # Calculate content layout
            if font:
                bbox = font.getbbox(text)
                text_width = bbox[2] - bbox[0] if bbox else len(text) * 10
            else:
                text_width = len(text) * 10

            icon_spacing = 6 if icon_type else 0
            total_content_width = (
                text_width + icon_size + icon_spacing if icon_type else text_width
            )

            content_start_x = box_x + (box_width - total_content_width) // 2
            content_y = box_y + border + padding

            if icon_type:
                icon_x = content_start_x
                icon_y = content_y + (text_height - icon_size) // 2
                self._draw_icon(draw, icon_x, icon_y, icon_type, icon_size)

            text_x = (
                content_start_x + icon_size + icon_spacing
                if icon_type
                else content_start_x
            )
            text_y = content_y
            if font:
                draw.text((text_x, text_y), text, font=font, fill=0)
            else:
                draw.text((text_x, text_y), text, fill=0)

        # 2px margin top + box height
        return (2 + box_height, self.SPACING_MEDIUM)

    def _render_op_icon(self, draw: ImageDraw.Draw, y: int, op_data: dict, dry_run: bool) -> tuple[int, int]:
        icon_type = op_data.get("type", "sun")
        size = op_data.get("size", 32)
        
        if not dry_run and draw:
            # Center within content area
            icon_x = self._get_left_margin() + (self._get_content_width() - size) // 2
            # SPACING_SMALL top margin
            icon_y = y + self.SPACING_SMALL
            self._draw_icon(draw, icon_x, icon_y, icon_type, size)
            
        # Top margin + icon size
        return (self.SPACING_SMALL + size, self.SPACING_SMALL)

    def _render_op_image(self, img: Image.Image, y: int, op_data: dict, dry_run: bool) -> tuple[int, int]:
        image = op_data.get("image")
        if not image:
            return (0, 0)
            
        target_width = self._get_content_width()
        image = self._fit_image_width(image, target_width)
        op_data["image"] = image
        final_height = image.height

        if not dry_run and img:
            img_to_draw = image
            if img_to_draw.mode != "1":
                img_to_draw = img_to_draw.convert("1")

            img_x = self._get_left_margin() + (target_width - img_to_draw.width) // 2
            # SPACING_SMALL top margin
            img_y = y + self.SPACING_SMALL
            img.paste(img_to_draw, (img_x, img_y))
        
        return (final_height + self.SPACING_SMALL, self.SPACING_MEDIUM)  # Height + top margin

    @staticmethod
    def _fit_image_width(image: Image.Image, target_width: int) -> Image.Image:
        """Make an image fit the printable width without spoiling line art.

        Drawings (1-bit images) a few dots too wide are trimmed to their inked
        area when that fits, so nothing is resampled. Otherwise they're scaled
        and thresholded, not dithered, which would break thin strokes into
        speckle. Photos and other greyscale images scale smoothly and are
        dithered later.
        """
        if image.width <= target_width:
            return image
        if image.mode == "1":
            inked = ImageOps.invert(image.convert("L")).getbbox()
            if inked is None:
                return image.crop((0, 0, target_width, image.height))
            left, _, right, _ = inked
            if right - left <= target_width:
                # Keep the drawing centred on the paper as it was laid out.
                centre = (left + right) / 2
                start = int(round(centre - target_width / 2))
                start = max(0, min(start, image.width - target_width))
                start = min(start, left)
                start = max(start, right - target_width)
                return image.crop((start, 0, start + target_width, image.height))
            height = max(1, round(image.height * target_width / image.width))
            scaled = image.convert("L").resize((target_width, height), Image.Resampling.LANCZOS)
            return scaled.point(lambda value: 255 if value >= 128 else 0).convert("1", dither=Image.Dither.NONE)
        height = max(1, round(image.height * target_width / image.width))
        return image.resize((target_width, height), Image.Resampling.LANCZOS)

    def _render_op_qr(self, img: Image.Image, y: int, op_data: dict, dry_run: bool) -> tuple[int, int]:
        # Reuse key if already generated
        qr_img = op_data.get("_qr_img")
        if not qr_img:
            qr_img = self._generate_qr_image(
                op_data["data"],
                op_data["size"],
                op_data["ec"],
                op_data.get("fixed", False),
            )
            op_data["_qr_img"] = qr_img
            
        if not qr_img:
            return (0, 0)

        # For height calc we assume scaling happens same way
        max_qr_width = self._get_content_width()
        qr_width = qr_img.width
        qr_height = qr_img.height
        if qr_width > max_qr_width:
             # re-sim resize
             scale_factor = max_qr_width / qr_width
             qr_width = int(qr_width * scale_factor)
             qr_height = int(qr_height * scale_factor)

        if not dry_run and img:
            # Check constraints and flush if needed logic is upstream
            # But here we assume it fits or is resized.
            
            # Since we recalculated qr_width/qr_height for constraint, use it for resize
            if qr_img.width > max_qr_width:
                qr_img = qr_img.resize((qr_width, qr_height), Image.NEAREST)
            
            # Center in content area
            qr_x = self._get_left_margin() + (self._get_content_width() - qr_width) // 2
            qr_y = y + self.SPACING_SMALL
            img.paste(qr_img, (qr_x, qr_y))

        return (qr_height + self.SPACING_SMALL, self.SPACING_SMALL)

    def _render_op_article_block(self, img: Image.Image, draw: ImageDraw.Draw, y: int, op_data: dict, dry_run: bool) -> tuple[int, int]:
        """A story: the headline across the full width, then its QR code on the
        left with the summary beside it, like a picture and its caption."""
        qr_size = op_data.get("qr_size", 64)

        qr_img = op_data.get("_qr_img")
        if not qr_img and op_data.get("url"):
            # One pixel per module, then a whole-number scale so every module
            # prints the same size (smooth resampling smears them).
            qr_raw = self._generate_qr_image(op_data["url"], 1, "M", False)
            if qr_raw:
                # At least 3 dots per module, or phones struggle to read it.
                scale = max(3, qr_size // qr_raw.width)
                qr_img = qr_raw.resize((qr_raw.width * scale, qr_raw.height * scale), Image.NEAREST)
            op_data["_qr_img"] = qr_img

        left = self._get_left_margin()
        full_width = self.PRINTER_WIDTH_DOTS - left - self.SPACING_SMALL
        drawing = not dry_run and draw is not None
        offset = 2

        # Source (optional; RSS prints it once as a heading instead)
        source = op_data.get("source", "")
        if source:
            source_font = self._get_font("caption")
            if source_font and drawing:
                source_text = source.upper()
                while source_text and source_font.getlength(source_text) > full_width:
                    source_text = source_text[:-1]
                draw.text((left, y + offset), source_text, font=source_font, fill=0)
            offset += self._get_line_height_for_style("caption")

        # Headline, full width
        title_font = self._get_font("bold")
        title_line_height = self._get_line_height_for_style("bold")
        title_lines = self._wrap_text_by_width(op_data.get("title", ""), title_font, full_width) if title_font else []
        for line in title_lines:
            if drawing:
                draw.text((left, y + offset), line, font=title_font, fill=0)
            offset += title_line_height

        # Code on the left, summary beside it (or full width without a code)
        summary_font = self._get_font("regular")
        summary_line_height = self._get_line_height_for_style("regular")
        gap = 12
        if qr_img:
            offset += self.SPACING_SMALL
            summary_x = left + qr_img.width + gap
            max_lines = max(1, (qr_img.height + 2) // summary_line_height)
        else:
            offset += 2
            summary_x = left
            max_lines = op_data.get("max_summary_lines", 3)
        summary_width = self.PRINTER_WIDTH_DOTS - summary_x - self.SPACING_SMALL

        summary = op_data.get("summary") or ("Scan to read the full story." if qr_img else "")
        summary_lines = []
        if summary_font and summary:
            all_lines = self._wrap_text_by_width(summary, summary_font, summary_width + 4)
            summary_lines = all_lines[:max_lines]
            if len(all_lines) > max_lines and summary_lines:
                # Show that the summary goes on, trimming words until the ellipsis fits.
                last = summary_lines[-1].rstrip(" ,.;:")
                while last and summary_font.getlength(last + "\u2026") > summary_width:
                    last = last.rsplit(" ", 1)[0] if " " in last else last[:-1]
                summary_lines[-1] = last + "\u2026"

        if drawing:
            if qr_img and img is not None:
                img.paste(qr_img, (left, y + offset))
            for index, line in enumerate(summary_lines):
                draw.text((summary_x, y + offset + index * summary_line_height), line, font=summary_font, fill=0)

        body_height = len(summary_lines) * summary_line_height
        if qr_img:
            body_height = max(body_height, qr_img.height)
        offset += body_height + self.SPACING_SMALL

        return (offset, self.SPACING_MEDIUM)

    def _render_unified_bitmap(self, ops: list) -> Image.Image:
        """Render ALL buffer operations into one unified bitmap.

        Refactored to use a 2-pass system with dry-run capabilities
        to ensure height calculation perfectly matches drawing.
        """
        import qrcode as qr_lib

        if not ops:
            return None

        # Pass 1: Measure
        measured_content_height = 0
        last_spacing = 0
        for op_type, op_data in ops:
             h, s = self._render_op(None, None, 0, op_type, op_data, dry_run=True)
             if h > 0:
                 measured_content_height += h + s
                 last_spacing = s
             
        # Remove trailing spacing
        measured_content_height -= last_spacing
        
        # Content-only bitmap height. Cutter feed is now applied explicitly
        # after bitmap transmission for more consistent behavior across printers.
        total_height = measured_content_height + (self.SPACING_LARGE * 2)
        
        # Create Image
        width = self.PRINTER_WIDTH_DOTS
        img = Image.new("1", (width, total_height), 1)
        draw = ImageDraw.Draw(img)
        
        # Pass 2: Draw content from top (y=0); bottom = white = tear-edge clearance
        current_y = 0
        for op_type, op_data in ops:
             h, s = self._render_op(img, draw, current_y, op_type, op_data, dry_run=False)
             if h > 0:
                 current_y += h + s
        
        # Draw Selection Mode Visual Indicator
        if app.selection_mode.is_selection_mode_active():
            # Draw a thin dashed line along the left side
            # 2px wide, dashed
            
            line_x = 0
            line_width = 2
            dash_length = 8
            gap_length = 4
            
            for y in range(0, current_y, dash_length + gap_length):
                segment_end = min(y + dash_length, current_y)
                if segment_end > y:
                    draw.rectangle(
                        [line_x, y, line_x + line_width - 1, segment_end - 1], 
                        fill=0
                    )

        # Rotate
        img = img.rotate(180)
        return img



    def _draw_icon(
        self, draw: ImageDraw.Draw, x: int, y: int, icon_type: str, size: int
    ):
        """Draw an icon bitmap, loading from PNG files in icons/regular folder only.

        Only icons from the icons/regular folder are used. If an icon PNG file is not found,
        the function returns early without drawing anything.

        Args:
            draw: ImageDraw object
            x, y: Top-left corner
            icon_type: Type of icon (sun, cloud, rain, snow, storm, etc.)
            size: Icon size in pixels
        """
        # Map icon names to Phosphor icon file names
        icon_aliases = {
            # Common aliases
            "mail": "envelope",
            "email": "envelope",
            "time": "clock",
            "settings": "gear",
            "location": "map-pin",
            "pin": "map-pin",
            "home": "house",
            "menu": "list",
            "search": "magnifying-glass",
            "magnifying-glass": "magnifying-glass",
            "magnifying_glass": "magnifying-glass",
            "save": "floppy-disk",
            "floppy": "floppy-disk",
            "checkmark": "check",
            "check": "check",
            "close": "x",
            "delete": "trash",
            "refresh": "arrows-clockwise",
            "clear": "sun",
            "note-pencil": "note-pencil",
            "note": "note-pencil",
            "calendar-blank": "calendar-blank",
            "calendar": "calendar-blank",
            "envelope-open": "envelope-open",
            "cloud-sun": "cloud-sun",
            "moon-stars": "moon-stars",
            "grid-nine": "grid-nine",
            "path": "path",
            "hourglass": "hourglass",
            "check-square": "check-square",
            "desktop": "desktop",
            "quotes": "quotes",
            "plugs": "plugs",
            "newspaper": "newspaper",
            "rss": "rss",
            "arrow_right": "arrow-right",
            "wifi": "wifi-high",
            # Weather icons
            "rain": "cloud-rain",
            "snow": "cloud-snow",
            "snowflake": "snowflake",
            "storm": "cloud-lightning",
            "thunder": "cloud-lightning",
            "lightning": "cloud-lightning",
            "cloud-fog": "cloud-fog",
            "fog": "cloud-fog",
            "mist": "cloud-fog",
            "cloud-moon": "cloud-moon",
            "sun-horizon": "sun-horizon",
            "thermometer": "thermometer",
            "thermometer-hot": "thermometer-hot",
            "thermometer-cold": "thermometer-cold",
            "wind": "wind",
            "rainbow": "rainbow",
            "rainbow-cloud": "rainbow-cloud",
        }

        # Use mapped alias or original icon name
        file_name = icon_aliases.get(icon_type.lower(), icon_type.lower())

        # Try to load PNG from icons/regular directory
        # Get project root (go up from app/drivers/ to app/, then up to project root)
        app_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # app/
        project_root = os.path.dirname(app_dir)  # project root
        icon_path = os.path.join(project_root, "icons", "regular", f"{file_name}.png")

        if os.path.exists(icon_path):
            try:
                icon_img = Image.open(icon_path)
                # Resize if needed
                if icon_img.size != (size, size):
                    icon_img = icon_img.resize((size, size), Image.NEAREST)

                # Convert to 1-bit if not already
                if icon_img.mode != "1":
                    icon_img = icon_img.convert("1")

                # Draw pixels onto the main image
                # We need to access the underlying image from ImageDraw
                # ImageDraw has a private `_image` attribute, but safer to use `draw.im`
                # Actually, we can iterate pixels and draw them
                width, height = icon_img.size
                pixels = icon_img.load()
                for py in range(height):
                    for px in range(width):
                        # In PIL '1' mode: 0=black, 1=white
                        # We want to draw black pixels (0) onto white background
                        pixel = pixels[px, py]
                        if pixel == 0:
                            draw.point((x + px, y + py), fill=0)

                return  # Successfully drew from file
            except Exception:
                return  # Failed to load, skip icon

        # PNG file doesn't exist - skip (no programmatic fallback)
        return







    def _generate_qr_image(
        self, data: str, size: int, error_correction: str, fixed_size: bool
    ) -> Image.Image:
        """Generate a QR code as a PIL Image.

        Args:
            data: Data to encode
            size: Target size in pixels (used when fixed_size=True)
            error_correction: L/M/Q/H
            fixed_size: If True, resize output to consistent dimensions
        """
        if not data:
            return None

        try:
            import qrcode

            ec_map = {
                "L": qrcode.constants.ERROR_CORRECT_L,
                "M": qrcode.constants.ERROR_CORRECT_M,
                "Q": qrcode.constants.ERROR_CORRECT_Q,
                "H": qrcode.constants.ERROR_CORRECT_H,
            }
            ec_level = ec_map.get(
                error_correction.upper(), qrcode.constants.ERROR_CORRECT_L
            )

            # Use version 1 and let it auto-fit, then resize for consistency
            # Generate at higher resolution (box_size) for better quality when scaling
            box_size = max(size, 8) if fixed_size else size
            qr = qrcode.QRCode(
                version=1,
                error_correction=ec_level,
                box_size=box_size,
                border=1,
            )
            qr.add_data(data)
            qr.make(fit=True)

            qr_img = qr.make_image(fill_color="black", back_color="white")
            qr_img = qr_img.convert("1")

            # If fixed_size, resize all QR codes to the same dimensions
            if fixed_size:
                # Target size: 80x80 pixels for consistent appearance (for standalone QR codes)
                target_size = 80
                # Use LANCZOS for better quality when scaling
                qr_img = qr_img.resize((target_size, target_size), Image.LANCZOS)

            return qr_img
        except Exception:
            return None

    def _incident_log_path(self) -> Path:
        configured = os.environ.get("PC1_PRINTER_INCIDENT_LOG", "").strip()
        if configured:
            return Path(configured)
        project_root = Path(__file__).resolve().parents[2]
        return project_root / "printer-incidents.log"

    def _record_transport_incident(self, event: str, **details):
        """Persist one bounded incident record without logging normal jobs to SD."""
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event": event,
            "transport": self.transport_name,
            "port": self.port,
            **({} if self._is_usb else {"baudrate": self.baudrate}),
            **details,
        }
        logger.error("Printer transport incident %s: %s", event, details)

        try:
            encoded = (json.dumps(payload, default=str, sort_keys=True) + "\n").encode(
                "utf-8"
            )
            path = self._incident_log_path()
            backup = path.with_name(f"{path.stem}.previous{path.suffix}")
            with self._incident_lock:
                path.parent.mkdir(parents=True, exist_ok=True)
                current_size = path.stat().st_size if path.exists() else 0
                if current_size + len(encoded) > self.INCIDENT_LOG_MAX_BYTES:
                    backup.unlink(missing_ok=True)
                    path.replace(backup)
                with path.open("ab") as incident_file:
                    incident_file.write(encoded)
        except Exception:
            # Incident reporting must not replace the original printer failure.
            logger.debug("Could not persist printer incident", exc_info=True)

    def _encode_raster_strip(self, strip: Image.Image) -> bytes:
        """Encode one independently framed GS v 0 strip plus recovery guards."""
        strip = strip.convert("1")
        width, height = strip.size
        if width % 8 != 0:
            raise ValueError("Raster strip width must be byte-aligned")

        bytes_per_row = width // 8
        header = b"\x1d\x76\x30\x00" + bytes(
            [
                bytes_per_row & 0xFF,
                (bytes_per_row >> 8) & 0xFF,
                height & 0xFF,
                (height >> 8) & 0xFF,
            ]
        )
        payload = bytes(byte ^ 0xFF for byte in strip.tobytes())
        guards = b"\x00" * self.RASTER_GUARD_BYTES
        return header + payload + guards

    def _encode_blank_rows(self, rows: int) -> bytes:
        """Encode ``rows`` of blank paper as 1-byte-wide GS v 0 rasters.

        Feed commands are dropped if they arrive while the printer is still
        printing, but blank raster rows always advance the paper in order.
        """
        out = bytearray()
        remaining = max(0, int(rows))
        while remaining > 0:
            height = min(remaining, 255)
            out += b"\x1d\x76\x30\x00\x01\x00" + bytes([height, 0])
            out += b"\x00" * height + b"\x00" * self.RASTER_GUARD_BYTES
            remaining -= height
        return bytes(out)

    def _wait_for_busy_clear(self) -> tuple[float, bool, bool]:
        """Advisory DTR wait returning (seconds, asserted, timed_out)."""
        if self._read_busy_pin() != 1:
            return 0.0, False, False

        wait_started = time.monotonic()
        time.sleep(self.BUSY_PIN_DEBOUNCE_SECONDS)
        if self._read_busy_pin() != 1:
            return time.monotonic() - wait_started, False, False

        while self._read_busy_pin() == 1:
            elapsed = time.monotonic() - wait_started
            if elapsed >= self.BUSY_PIN_WAIT_TIMEOUT:
                return elapsed, True, True
            time.sleep(self.BUSY_PIN_POLL_SECONDS)

        return time.monotonic() - wait_started, True, False

    def _flush_serial(self):
        if not self.ser or not self.ser.is_open:
            raise PrinterTransportError("Printer interface is unavailable")
        try:
            self.ser.flush()
        except Exception as exc:
            raise PrinterTransportError("Printer serial flush failed") from exc

    def request_cancel(self) -> None:
        """Request that the active receipt stop at the next safe raster boundary."""
        self._cancel_event.set()

    def clear_cancel_request(self) -> None:
        """Prepare the transport for a new logical print job."""
        self._cancel_event.clear()

    def is_cancel_requested(self) -> bool:
        return self._cancel_event.is_set()

    def _send_bitmap(self, img: Image.Image):
        """Send a bitmap as guarded, consecutive raster strips.

        Strips are protocol boundaries, not separate print jobs: there are no
        feeds or printer-idle waits between them. Flushing the host UART at each
        boundary keeps a future cancellation from leaving unsent bytes queued.
        """
        if img is None:
            return {}

        width, height = img.size
        if width % 8 != 0:
            new_width = ((width // 8) + 1) * 8
            new_img = Image.new("1", (new_width, height), 1)
            new_img.paste(img, (0, 0))
            img = new_img
            width = new_width
        img = img.convert("1")

        started = time.monotonic()
        stats = {
            "width": width,
            "height": height,
            "strips": 0,
            "bytes_sent": 0,
            "busy_wait_events": 0,
            "busy_wait_seconds": 0.0,
            "busy_pin_timed_out": False,
            "cancelled": False,
            "transport": "usb" if self._is_usb else "serial",
        }
        # USB has its own flow control: writes block while the printer's
        # buffer is full. The DTR pin and small chunks only matter on serial.
        consult_busy_pin = not self._is_usb
        chunk_bytes = None if self._is_usb else self.SERIAL_WRITE_CHUNK_BYTES
        active_strip = 0
        command = b""
        command_sent = 0

        try:
            for active_strip, top in enumerate(
                range(0, height, self.RASTER_STRIP_ROWS), start=1
            ):
                # A strip is one complete GS v 0 command. Stopping here avoids
                # leaving the printer inside a partially transmitted raster
                # payload, which could desynchronize every command after it.
                if self.is_cancel_requested():
                    stats["cancelled"] = True
                    stats["cancelled_after_strip"] = stats["strips"]
                    break

                bottom = min(top + self.RASTER_STRIP_ROWS, height)
                command = self._encode_raster_strip(img.crop((0, top, width, bottom)))
                command_sent = 0

                step = chunk_bytes or len(command)
                for offset in range(0, len(command), step):
                    if consult_busy_pin:
                        waited, asserted, timed_out = self._wait_for_busy_clear()
                        stats["busy_wait_seconds"] += waited
                        if asserted:
                            stats["busy_wait_events"] += 1
                        if timed_out:
                            stats["busy_pin_timed_out"] = True
                            consult_busy_pin = False
                            self._record_transport_incident(
                                "busy_pin_timeout",
                                strip=active_strip,
                                waited_seconds=round(waited, 3),
                            )

                    chunk = command[offset : offset + step]
                    written = self._write(chunk)
                    command_sent += written
                    stats["bytes_sent"] += written

                command = b""
                if not self._is_usb:
                    # This waits for the host UART only, not printer
                    # mechanical idle. Over USB the next write already waits
                    # for the previous transfer, so no per-strip drain.
                    self._flush_serial()
                stats["strips"] = active_strip

            if self.is_cancel_requested():
                stats["cancelled"] = True
                stats["cancelled_after_strip"] = stats["strips"]

            stats["elapsed_seconds"] = time.monotonic() - started
            self.last_transport_stats = dict(stats)
            if stats["cancelled"]:
                logger.info(
                    "Bitmap transport cancelled after strip=%d bytes=%d elapsed=%.3fs",
                    stats["strips"],
                    stats["bytes_sent"],
                    stats["elapsed_seconds"],
                )
                return stats

            logger.info(
                "Bitmap transport complete (%s): %dx%d strips=%d bytes=%d elapsed=%.3fs "
                "busy_waits=%d busy_seconds=%.3f",
                stats["transport"],
                width,
                height,
                stats["strips"],
                stats["bytes_sent"],
                stats["elapsed_seconds"],
                stats["busy_wait_events"],
                stats["busy_wait_seconds"],
            )
            return stats
        except Exception as exc:
            if isinstance(exc, PrinterTransportError):
                stats["bytes_sent"] += exc.bytes_written
                partial = command_sent + exc.bytes_written
                if command and partial > 0:
                    self._owe_raster_bytes(len(command) - partial)
            stats["elapsed_seconds"] = time.monotonic() - started
            stats["failed_strip"] = active_strip
            stats["error"] = str(exc)
            self.last_transport_stats = dict(stats)
            self._record_transport_incident(
                "bitmap_send_failed",
                width=width,
                height=height,
                strip=active_strip,
                bytes_sent=stats["bytes_sent"],
                error=str(exc),
            )
            logger.exception("Bitmap transport failed at strip %d", active_strip)
            if isinstance(exc, PrinterTransportError):
                raise
            raise PrinterTransportError("Bitmap transport failed") from exc

    def _owe_raster_bytes(self, count: int) -> None:
        """Remember that a raster command was cut off ``count`` bytes short."""
        if count > 0:
            # The printer can only be inside one command, so this is a maximum.
            self._resync_bytes = max(getattr(self, "_resync_bytes", 0), int(count))
            logger.warning(
                "Raster command cut off %d bytes short; padding before next write",
                count,
            )

    def _pay_raster_debt(self) -> None:
        """Finish a cut-off raster command with NUL bytes (blank dots).

        The printer is still waiting for the rest of that GS v 0 payload. NULs
        complete it as blank rows; if the printer was reset meanwhile, NUL is
        ignored in command mode. Either way the next command is read as one.
        """
        owed = getattr(self, "_resync_bytes", 0)
        if owed <= 0:
            return
        self._resync_bytes = 0
        try:
            self._write_all(b"\x00" * owed)
        except PrinterTransportError as exc:
            self._resync_bytes = owed - exc.bytes_written
            # None of the caller's own bytes went out.
            raise PrinterTransportError(
                f"Printer write failed while finishing a cut-off raster ({self.transport_name})",
                bytes_written=0,
            ) from exc

    def _write(self, data: bytes) -> int:
        """Write every byte or raise instead of silently accepting truncation."""
        if not data:
            return 0
        with self._io_lock:
            self._pay_raster_debt()
            return self._write_all(data)

    def _write_all(self, data: bytes) -> int:
        with self._io_lock:
            if not self.ser or not self.ser.is_open:
                raise PrinterTransportError("Printer interface is unavailable")
            if self._is_usb and getattr(self, "_usb_stalled", False):
                # Don't spend the full write timeout on every command of a job
                # while the printer is known to be stuck.
                try:
                    self.ser.flush(timeout=self.USB_STALL_PROBE_SECONDS)
                except Exception as exc:
                    self._note_transport_error(exc)
                    raise PrinterTransportError(
                        f"USB printer is still not accepting data ({exc})"
                    ) from exc
                self._usb_stalled = False
            total_written = 0
            view = memoryview(data)
            while total_written < len(data):
                try:
                    written = self.ser.write(view[total_written:])
                except Exception as exc:
                    # A USB write that timed out may still have sent a prefix.
                    total_written += max(0, int(getattr(exc, "bytes_written", 0) or 0))
                    self._note_transport_error(exc)
                    if isinstance(exc, UsbPrinterTimeout):
                        self._usb_stalled = True
                        # usblp counts a queued transfer as written, so the
                        # true cut-off point is unknown: owe a whole strip.
                        self._owe_full_strip()
                    raise PrinterTransportError(
                        f"Printer write failed after {total_written}/{len(data)} bytes "
                        f"({self.transport_name})",
                        bytes_written=total_written,
                    ) from exc
                if not written or written < 0:
                    raise PrinterTransportError(
                        f"Printer write made no progress at {total_written}/{len(data)} bytes",
                        bytes_written=total_written,
                    )
                total_written += int(written)
            return total_written

    @property
    def RASTER_RESYNC_BYTES(self) -> int:
        """Largest raster command the driver sends: one full-width strip."""
        return 8 + (self.PRINTER_WIDTH_DOTS // 8) * self.RASTER_STRIP_ROWS + self.RASTER_GUARD_BYTES

    def _owe_full_strip(self) -> None:
        """Pad a whole strip of NULs next time: completes any cut-off raster
        command, and NUL is ignored in command mode if none was cut off."""
        self._resync_bytes = max(getattr(self, "_resync_bytes", 0), self.RASTER_RESYNC_BYTES)

    def _note_transport_error(self, exc: BaseException) -> None:
        """Mark the USB handle dead when the error means the device is gone."""
        if (
            self._is_usb
            and isinstance(exc, OSError)
            and exc.errno in self._USB_GONE_ERRNOS
        ):
            self._transport_failed = True

    def _drain(self, timeout: Optional[float] = None) -> None:
        """Wait until the transport has handed everything to the printer."""
        with self._io_lock:
            if not self.ser or not self.ser.is_open:
                raise PrinterTransportError("Printer interface is unavailable")
            try:
                if self._is_usb and timeout is not None:
                    self.ser.flush(timeout=timeout)
                else:
                    self.ser.flush()
            except Exception as exc:
                self._note_transport_error(exc)
                if self._is_usb:
                    # A transfer may be pending or lost mid-command.
                    self._owe_full_strip()
                    if isinstance(exc, UsbPrinterTimeout):
                        self._usb_stalled = True
                raise PrinterTransportError(
                    f"Printer drain failed ({self.transport_name})"
                ) from exc

    def _read(self, size: int = 1, timeout: float = 1.0) -> bytes:
        """Read bytes from serial interface. Returns empty bytes on error."""
        try:
            if self.ser and self.ser.is_open:
                old_timeout = self.ser.timeout
                self.ser.timeout = timeout
                data = self.ser.read(size)
                self.ser.timeout = old_timeout
                return data
        except Exception:
            pass
        return b""

    # DLE EOT 4 (paper roll sensor): bits 5-6 set means paper end. Measured on
    # the QR204: 0x12 with paper loaded, 0x72 with the roll removed. Roughly
    # one query in 30 gets no reply, so retry before giving up.
    PAPER_STATUS_ATTEMPTS = 3
    # With paper queries off on serial, try again once every this many checks.
    PAPER_QUERY_RETRY_EVERY = 20
    PAPER_END_BITS = 0x60

    def check_paper(self) -> str:
        """Return "ok", "out" or "unknown" from the printer's paper sensor.

        "unknown" (no reply, e.g. serial without RX wired) never blocks a print.
        """
        if not self.ser or not self.ser.is_open:
            return "unknown"
        if getattr(self, "_paper_query_disabled", False) and not self._is_usb:
            # Retry now and then: the printer may have been booting the first
            # time, rather than RX not being wired.
            self._paper_skips = getattr(self, "_paper_skips", 0) + 1
            if self._paper_skips < self.PAPER_QUERY_RETRY_EVERY:
                return "unknown"
            self._paper_skips = 0
        status = "unknown"
        answered = False
        with self._io_lock:
            for _ in range(self.PAPER_STATUS_ATTEMPTS):
                try:
                    self.ser.reset_input_buffer()
                except Exception:
                    pass
                try:
                    self._write(b"\x10\x04\x04")  # DLE EOT 4
                except Exception:
                    break
                reply = self._read(1, timeout=0.3)
                if reply:
                    answered = True
                    byte = reply[-1]
                    status = "out" if (byte & self.PAPER_END_BITS) == self.PAPER_END_BITS else "ok"
                    break
            else:
                if not self._is_usb and not getattr(self, "_paper_answered", False):
                    # Serial units often have no RX wire: every query would
                    # cost ~0.9 s per receipt for nothing. Mostly stop asking.
                    if not getattr(self, "_paper_query_disabled", False):
                        logger.info("Printer never answered paper queries on serial; skipping them")
                    self._paper_query_disabled = True
        if answered:
            # Only a real reply changes the cached state: a missed reply must
            # not clear a confirmed paper-out.
            self._paper_answered = True
            self._paper_query_disabled = False
            self.paper_out = status == "out"
        return status

    def is_printer_busy(self) -> bool:
        """Check if printer is currently busy/printing using DLE EOT 1.

        Returns:
            True if printer is busy (offline), False if ready (online)
            Returns False on error (assume ready to allow printing)
        """
        try:
            # Send DLE EOT 1 - Real-time printer status
            self._write(b"\x10\x04\x01")  # DLE EOT 1

            # Read response (1 byte)
            response = self._read(1, timeout=0.5)

            if len(response) == 0:
                return False  # No response, assume ready

            status_byte = response[0]

            # Bit 3: 0 = Online (ready), 1 = Offline (busy/printing)
            is_offline = (status_byte & 0x08) != 0

            return is_offline

        except Exception:
            return False  # On error, assume ready

    def wait_for_idle(self, timeout: float = 3.0, quiet_period: float = 0.35):
        """Wait briefly for the printer to finish any trailing mechanical activity.

        This is intentionally conservative: we first let the transport settle,
        then poll real-time status when available. If the printer never answers
        status queries, we still keep a short quiet-period delay so back-to-back
        jobs do not overlap at the paper/feed stage.
        """
        if not self.ser or not self.ser.is_open:
            return

        deadline = time.time() + max(timeout, quiet_period)
        busy_pin_seen = False
        busy_seen = False

        # Give the printer firmware a moment after serial flush/feed commands.
        time.sleep(min(0.15, quiet_period))

        busy_pin_level = self._read_busy_pin()
        if busy_pin_level is not None:
            while time.time() < deadline:
                busy_pin_level = self._read_busy_pin()
                if busy_pin_level == 1:
                    busy_pin_seen = True
                    time.sleep(0.05)
                    continue
                if busy_pin_seen:
                    time.sleep(quiet_period)
                    return
                remaining = deadline - time.time()
                if remaining > 0:
                    time.sleep(min(quiet_period, remaining))
                return

        while time.time() < deadline:
            busy = self.is_printer_busy()
            if busy:
                busy_seen = True
                time.sleep(0.1)
                continue
            if busy_seen:
                time.sleep(quiet_period)
            else:
                remaining = deadline - time.time()
                if remaining > 0:
                    time.sleep(min(quiet_period, remaining))
            return

    # Bound on how long shutdown waits for a receipt or the last USB transfer.
    # Shutdown must fit inside the service's TimeoutStopSec (10 s).
    CLOSE_LOCK_TIMEOUT = 3.0
    CLOSE_DRAIN_TIMEOUT = 1.0

    def close(self):
        """Shut the transport down for good: no reconnects after this.

        Takes the I/O lock so it cannot close a handle a worker is still
        initialising, and drains the last USB transfer before closing it.
        """
        self._closing = True
        self._auto_reconnect = False
        locked = self._io_lock.acquire(timeout=self.CLOSE_LOCK_TIMEOUT)
        if not locked:
            logger.warning("Printer still busy after %.0fs; closing anyway", self.CLOSE_LOCK_TIMEOUT)
        try:
            self._close_handles(drain=locked)
        finally:
            if locked:
                self._io_lock.release()

    def _close_handles(self, drain: bool = True):
        # Without the lock, draining would block on it again; just close.
        if drain and self.ser is not None and self._is_usb and self.ser.is_open:
            try:
                self._drain(timeout=self.CLOSE_DRAIN_TIMEOUT)
            except Exception:
                logger.warning("USB printer did not drain before close", exc_info=True)
        if self._busy_handle:
            try:
                self._busy_handle.close()
            except Exception:
                pass
            self._busy_handle = None
        if self._busy_chip:
            try:
                self._busy_chip.close()
            except Exception:
                pass
            self._busy_chip = None
        if self.ser and self.ser.is_open:
            try:
                self.ser.close()
            except Exception:
                pass
            self.ser = None

    def clear_hardware_buffer(self):
        """Clear the printer's hardware buffer - call at startup to prevent garbage."""
        import time

        try:
            with self._io_lock:
                # Clear software buffer
                self.print_buffer.clear()
                self.lines_printed = 0
                self.max_lines = 0

                if self._is_usb:
                    # Finish any raster command left open by an earlier run.
                    self._write(b"\x00" * self.RASTER_RESYNC_BYTES)
                    self._resync_bytes = 0

                # Cancel any in-progress print job
                self._write(b"\x18")  # CAN - Cancel print data in page mode
                time.sleep(0.05)

                # ESC @ - Hardware reset (clears all settings and buffer)
                self._write(b"\x1b\x40")
                self._applied_darkness = "normal"
                time.sleep(0.3)

                # Re-apply ASCII mode settings after reset
                self._apply_ascii_settings()
        except Exception:
            pass

    def _apply_ascii_settings(self, strict: bool = False):
        """Apply ASCII-only mode settings for bitmap rendering."""
        try:
            # Cancel Chinese character mode (confirmed in QR204 manual)
            self._write(b"\x1c\x2e")  # FS . (1C 2E) - Cancel Chinese mode

            # Select USA character set (confirmed in QR204 manual)
            self._write(b"\x1b\x52\x00")  # ESC R 0 (1B 52 00) - USA character set

            # Select code page PC437 (confirmed in QR204 manual)
            self._write(b"\x1b\x74\x00")  # ESC t 0 (1B 74 00) - Code page PC437 (US)

            # Note: No ESC { rotation needed - we rotate bitmaps in software
        except Exception:
            if strict:
                raise

    def _initialize_printer(self, strict: bool = False) -> bool:
        """Send initialization commands to ensure ASCII-only mode.

        Returns False if the printer could not be written to, or raises when
        ``strict``.
        """
        import time

        try:
            # Clear any garbage in the printer buffer. Over USB a transfer
            # discarded on close can leave the printer inside a raster
            # command, so send a whole strip of NULs to finish it.
            self._write(b"\x00" * (self.RASTER_RESYNC_BYTES if self._is_usb else 5))
            self._resync_bytes = 0
            time.sleep(0.1)

            # ESC @ - Hardware reset (clears all settings)
            self._write(b"\x1b\x40")
            self._applied_darkness = "normal"
            time.sleep(0.3)

            # Apply ASCII settings
            self._apply_ascii_settings(strict=strict)
            return True
        except Exception:
            if strict:
                raise
            logger.debug("Printer initialization failed", exc_info=True)
            return False

    def _ensure_ascii_mode(self):
        """Re-send commands to ensure printer stays in ASCII mode."""
        try:
            # Cancel Chinese mode (confirmed in QR204 manual)
            self._write(b"\x1c\x2e")  # FS . (1C 2E)
            # Note: No rotation command needed - bitmaps are pre-rotated
        except Exception:
            pass

    def _sanitize_text(self, text: str) -> str:
        """Keep every character the receipt font can draw; stand in for the rest."""
        return printable_text(text, self._get_font("regular"))



    def is_max_lines_exceeded(self) -> bool:
        """Check if we've exceeded the maximum print length."""
        if self.max_lines <= 0:
            return False
        return self.lines_printed >= self.max_lines

    def was_truncated(self) -> bool:
        """Check if the last print was truncated due to max lines."""
        return self._max_lines_hit

    def print_text(self, text: str, style: str = "regular"):
        """Print text with specified style. Buffers for unified bitmap rendering.

        Handles multi-line text by splitting on newlines. Each line/paragraph
        will be wrapped to fit the printer width using font metrics.

        Available styles:
            - "regular": Normal body text
            - "bold": Bold text
            - "bold_lg": Large bold text (for headers)
            - "medium": Medium weight
            - "semibold": Semi-bold
            - "light": Light weight
            - "regular_sm": Small regular text
        """
        if not text:
            return

        # Split by newlines to handle multi-line text properly
        # Empty lines are preserved as blank lines for spacing
        lines = text.split("\n")

        # Safety: prevent unbounded buffer growth
        for line in lines:
            if len(self.print_buffer) >= self.MAX_BUFFER_SIZE:
                self.flush_buffer()
            # Buffer each line separately with the same style
            # Empty strings represent blank lines (preserved for spacing)
            self.print_buffer.append(("styled", {"text": line, "style": style}))

    def print_header(self, text: str, icon: str = None, icon_size: int = 24):
        """Print large bold header text in a drawn box.

        Args:
            text: Header text
            icon: Optional icon type to display inline (e.g., "check", "home")
            icon_size: Size of icon in pixels (default 24)
        """
        # Add a box operation to the buffer
        if len(self.print_buffer) >= self.MAX_BUFFER_SIZE:
            self.flush_buffer()
        box_data = {
            "text": text.upper(),
            "style": "bold_lg",
            "padding": 8,  # pixels of padding inside box
            "border": 2,  # border thickness in pixels
        }
        if icon:
            box_data["icon"] = icon
            box_data["icon_size"] = icon_size
        self.print_buffer.append(("box", box_data))

    def print_subheader(self, text: str):
        """Print a section title: bold, with a little air above it unless it
        follows the receipt top or a divider, which already leave room."""
        previous = self.print_buffer[-1] if self.print_buffer else None
        if previous is not None and not self._is_divider_or_box(previous):
            self.print_buffer.append(("space", self.SPACING_MEDIUM))
        self.print_text(text, "bold")

    @staticmethod
    def _is_divider_or_box(op) -> bool:
        op_type, data = op
        if op_type in ("box", "space", "feed"):
            return True
        if op_type == "styled":
            text = (data.get("text") or "").strip()
            return bool(text) and set(text) == {"-"}
        return False

    def print_body(self, text: str):
        """Print regular body text."""
        self.print_text(text, "regular")

    def print_caption(self, text: str):
        """Print small, light caption text."""
        self.print_text(text, "light")

    def print_bold(self, text: str):
        """Print bold text at normal size."""
        self.print_text(text, "bold")

    def print_line(self):
        """Print a single-line ASCII dashed separator that does not wrap."""
        font = self._get_font("light")
        available_width = self.PRINTER_WIDTH_DOTS - 4  # keep side margins

        try:
            bbox = font.getbbox("-") if font else None
            dash_width = (bbox[2] - bbox[0]) if bbox else max(1, self.font_size // 2)
        except Exception:
            dash_width = max(1, self.font_size // 2)

        dash_count = max(8, int(available_width // max(1, dash_width)))
        dash_count = min(dash_count, self.width)
        self.print_text("-" * dash_count, "light")

    def print_article_block(
        self,
        source: str,
        title: str,
        summary: str = "",
        url: str = "",
        qr_size: int = 64,
        title_width: int = 28,
        summary_width: int = 32,
        max_summary_lines: int = 3,
    ):
        """Print a story: headline, then its QR code with the summary beside it.

        Args:
            source: News source name
            title: Article headline
            summary: Article summary/description
            url: URL to encode as QR code
            qr_size: Size of QR code in pixels (default 64)
            title_width: Characters per line for title wrapping (fallback, uses pixel-based wrapping)
            summary_width: Characters per line for summary wrapping (fallback, uses pixel-based wrapping)
            max_summary_lines: Maximum summary lines to show
        """
        if len(self.print_buffer) >= self.MAX_BUFFER_SIZE:
            self.flush_buffer()

        # Wrap title and summary (fallback for pixel-based wrapping in renderer)
        from app.utils import wrap_text

        source = self._sanitize_text(source or "")
        title = self._sanitize_text(title or "")
        summary = self._sanitize_text(summary or "")
        title_wrapped = wrap_text(title, width=title_width, indent=0)
        summary_wrapped = []
        if summary:
            summary_wrapped = wrap_text(summary, width=summary_width, indent=0)[
                :max_summary_lines
            ]

        article_data = {
            "source": source,
            "title": title,
            "summary": summary,  # Store raw summary for pixel-based re-wrapping
            "title_wrapped": title_wrapped,
            "summary_wrapped": summary_wrapped,
            "url": url,
            "qr_size": qr_size,
            "max_summary_lines": max_summary_lines,
            "title_lines": len(title_wrapped),
            "summary_lines": len(summary_wrapped),
        }

        self.print_buffer.append(("article_block", article_data))

    def print_thick_line(self):
        """Print a bold separator line."""
        line = "━" * self.width
        self.print_text(line, "bold")





    def print_icon(self, icon_type: str, size: int = 32):
        """Print a weather/status icon.

        Args:
            icon_type: Type of icon (sun, cloud, rain, snow, storm, clear)
            size: Icon size in pixels (default 32)
        """
        if len(self.print_buffer) >= self.MAX_BUFFER_SIZE:
            self.flush_buffer()
        self.print_buffer.append(
            (
                "icon",
                {
                    "type": icon_type,
                    "size": size,
                },
            )
        )





    def print_image(self, image: Image.Image):
        """Print a generic PIL Image.

        The image will be:
        1. Resized to fit the paper width if too wide (maintaining aspect ratio).
        2. Centered horizontally.
        3. Converted to 1-bit monochrome if not already.

        Args:
            image: PIL Image object
        """
        if not image:
            return
            
        if len(self.print_buffer) >= self.MAX_BUFFER_SIZE:
            self.flush_buffer()
            
        self.print_buffer.append(
            (
                "image",
                {
                    "image": image,
                },
            )
        )



    def feed(self, lines: int = 3):
        """Feed paper (advance lines). Buffers for reverse-order printing."""
        self.print_buffer.append(("feed", lines))

    def print_space(self, dots: int):
        """Leave a blank gap of ``dots`` rows (8 rows = 1 mm)."""
        self.print_buffer.append(("space", int(dots)))

    def print_list_item(
        self,
        text: str,
        *,
        marker: str = "bullet",
        label: str = "",
        checked: bool = False,
        level: int = 0,
        style: str = "regular",
    ):
        """Print one list item with a hanging indent.

        marker: "bullet", "number" (shows ``label``, e.g. "1.") or
        "checkbox" (a drawn box, ticked when ``checked``).
        """
        if len(self.print_buffer) >= self.MAX_BUFFER_SIZE:
            self.flush_buffer()
        self.print_buffer.append(
            (
                "list_item",
                {
                    "text": text,
                    "marker": marker,
                    "label": label,
                    "checked": bool(checked),
                    "level": int(level),
                    "style": style,
                },
            )
        )

    def print_block(self, render, space_after: int = 0, text: str = ""):
        """Print a drawn block: ``render(width)`` returns a 1-bit image no wider
        than ``width`` dots. Used by the shared receipt parts in ``app.receipt``.
        ``text`` is the block's words, kept for logs and tests."""
        if len(self.print_buffer) >= self.MAX_BUFFER_SIZE:
            self.flush_buffer()
        self.print_buffer.append(("block", {"render": render, "space_after": int(space_after), "text": text}))

    def print_quote(self, text: str):
        """Print quoted text in italics beside a vertical bar."""
        if len(self.print_buffer) >= self.MAX_BUFFER_SIZE:
            self.flush_buffer()
        self.print_buffer.append(("quote", {"text": text}))

    def flush_buffer(self):
        """Flush the print buffer as ONE unified bitmap for speed.

        All text, feeds, and QR codes are rendered into a single tall image,
        rotated 180°, and sent as one raster graphics command.
        """
        with self._io_lock:
            self.top_printed = False  # the next receipt top starts a new print
            if not self.print_buffer:
                logger.debug("Flush called on empty buffer.")
                return

            logger.debug("Flushing buffer with %d ops...", len(self.print_buffer))


            # If max_lines is set, trim content from END of buffer
            total_lines_in_buffer = 0
            if self.max_lines > 0:
                for op_type, op_data in self.print_buffer:
                    if op_type == "text":
                        total_lines_in_buffer += op_data.count("\n") + 1

                lines_counted = 0
                trim_index = len(self.print_buffer)

                for i, (op_type, op_data) in enumerate(self.print_buffer):
                    if op_type == "text":
                        lines_in_item = op_data.count("\n") + 1
                        if lines_counted + lines_in_item > self.max_lines:
                            trim_index = i
                            self._max_lines_hit = True
                            break
                        lines_counted += lines_in_item

                if self._max_lines_hit:
                    self.print_buffer = self.print_buffer[:trim_index]

            # Add truncation message if needed
            if self._max_lines_hit:
                self.print_buffer.append(
                    ("text", f"-- TRUNCATED ({self.max_lines}/{total_lines_in_buffer}) --")
                )

            # Render everything as one unified bitmap
            ops = list(self.print_buffer)
            self.print_buffer.clear()

            img = self._render_unified_bitmap(ops)
            if img:
                logger.debug("Rendered unified bitmap: %s", img.size)
                # Last transport refresh of the job: a reconnect here resets
                # the printer, so darkness is applied after it, under this lock.
                self._refresh_transport()
                paper = self.check_paper()
                # A missed reply keeps the last confirmed state: if the roll
                # was out and nobody answered, it is still out.
                if paper == "out" or (paper == "unknown" and self.paper_out):
                    # Sending now would lose the receipt: the printer drops
                    # data while out of paper. Refuse it so the caller keeps it.
                    self.last_transport_stats = {"paper_out": True, "height": img.size[1]}
                    self._record_transport_incident("paper_out", height=img.size[1])
                    logger.warning("Printer is out of paper; receipt not printed")
                    raise PrinterPaperOutError("Printer is out of paper")
                self._apply_configured_darkness()
                transport_stats = self._send_bitmap(img)
                if transport_stats.get("cancelled") or self.is_cancel_requested():
                    logger.info("Skipping post-print feed after receipt cancellation")
                    if self._is_usb:
                        self._drain()
                    return
                # Ensure all data is transmitted before returning
                if not self._is_usb and self.ser and self.ser.is_open:
                    try:
                        self.ser.flush()
                    except Exception:
                        logger.exception("Serial flush failed")
                # Explicit post-print feed for cutter clearance.
                # Use feed_direct() because it sends both ESC d and ESC J variants
                # for better compatibility across printer firmwares.
                feed_lines = max(0, int(self.cutter_feed_dots / 24))
                if self._is_usb:
                    # Over USB the printer is still working through buffered
                    # rows here, and it ignores ESC d / ESC J while printing.
                    # Blank raster rows queue behind the receipt like any data.
                    feed = self._encode_blank_rows(self.cutter_feed_dots)
                    try:
                        self._write(feed)
                    except PrinterTransportError as exc:
                        if exc.bytes_written > 0:
                            self._owe_raster_bytes(len(feed) - exc.bytes_written)
                        # The receipt may not have reached the paper either.
                        raise
                    self._drain()
                elif feed_lines > 0:
                    try:
                        self.feed_direct(feed_lines)
                    except Exception:
                        logger.exception("Post-print feed failed")
                self.wait_for_idle()
                # Paper that runs out partway through is only visible now.
                if self.check_paper() == "out":
                    self.last_transport_stats = {**self.last_transport_stats, "paper_out": True}
                    self._record_transport_incident(
                        "paper_out_during_print", height=img.size[1]
                    )
                    logger.warning("Printer ran out of paper during the receipt")
                    # bytes_written > 0 marks the receipt as partly printed.
                    raise PrinterPaperOutError(
                        "Printer ran out of paper during the receipt",
                        bytes_written=max(1, int(self.last_transport_stats.get("bytes_sent") or 0)),
                    )
            else:
                logger.debug("No bitmap rendered from ops.")


    def reset_buffer(self, max_lines: int = 0):
        """Reset/clear the print buffer (call at start of new print job).

        Args:
            max_lines: Maximum lines for this print job (0 = no limit)
        """
        self.print_buffer.clear()
        self.top_printed = False  # see app.receipt.print_top
        # Reset line counter
        self.lines_printed = 0
        self.max_lines = max_lines
        self._max_lines_hit = False
        self._refresh_transport()
        # Darkness is applied in flush_buffer(), after the job's last
        # transport refresh and right before the bitmap.
        # Re-assert ASCII mode and rotation at start of each print job
        self._ensure_ascii_mode()

    def _apply_configured_darkness(self):
        """Send the configured darkness preset before a receipt.

        A non-normal preset (8 bytes) is re-sent on every job: the driver
        cannot see every printer reset (a serial power-cycle, a brown-out that
        does not re-enumerate USB). "normal" is an ESC @ reset, sent only when
        the printer is known to be at another level.
        """
        level = getattr(getattr(app.config, "settings", None), "print_darkness", "normal")
        self.apply_print_darkness(level, force=True)

    def apply_print_darkness(self, level: str, *, force: bool = False):
        if level not in self.PRINT_DARKNESS_PRESETS:
            level = "normal"
        already = getattr(self, "_applied_darkness", "normal") == level
        # "normal" means ESC @ (a full reset); never repeat that needlessly.
        if already and (level == "normal" or not force):
            return
        preset = self.PRINT_DARKNESS_PRESETS[level]
        try:
            if preset is None:
                # ESC @ restores the factory heat settings (and everything
                # else), so re-apply ASCII mode afterwards.
                self._write(b"\x1b\x40")
                time.sleep(0.3)
                self._apply_ascii_settings()
            else:
                n1, n2, n3, density = preset
                self._write(bytes([0x1B, 0x37, n1, n2, n3, 0x12, 0x23, density]))
            self._applied_darkness = level
        except Exception:
            logger.debug("Could not apply print darkness %s", level, exc_info=True)

    def set_cutter_feed(self, lines: int):
        """Set the cutter feed space (lines of white space at end of print).

        Primarily intended for internal overrides and test helpers.
        """
        self.cutter_feed_dots = lines * 24  # 24 dots per line at 203 DPI

    def feed_direct(self, lines: int = 3):
        """Feed paper directly, bypassing the buffer (for use after flushing in invert mode).

        After bitmap printing (GS v 0), we need to ensure paper feeds.
        Uses ESC d (Print and feed n lines) which should work after any print command.
        """
        if lines <= 0:
            return
        if self._is_usb:
            self._usb_feed(lines * 24)
            return

        try:
            # Small delay to let bitmap finish processing
            time.sleep(0.05)

            # ESC d n - Print and feed n lines (0x1B 0x64 n)
            # This command works after bitmap printing because it's a "print and feed" command
            # Even with no data to print, it should still feed the paper
            feed_amount = min(lines, 255)
            self._write(b"\x1b\x64" + bytes([feed_amount]))

            # Backup: Also send ESC J (feed by dots) in case ESC d doesn't work
            dots = lines * 24
            while dots > 0:
                chunk = min(dots, 255)
                self._write(b"\x1b\x4a" + bytes([chunk]))
                dots -= chunk

            # Flush to ensure all data is sent
            if self.ser and self.ser.is_open:
                self.ser.flush()
        except Exception:
            pass

    def feed_dots(self, dots: int = 12):
        """Feed paper by raw dot count (12 dots ~= half line)."""
        if dots <= 0:
            return
        if self._is_usb:
            self._usb_feed(dots)
            return
        remaining = int(dots)
        try:
            while remaining > 0:
                chunk = min(remaining, 255)
                self._write(b"\x1b\x4a" + bytes([chunk]))  # ESC J n
                remaining -= chunk
            if self.ser and self.ser.is_open:
                self.ser.flush()
        except Exception:
            pass

    def blip(self):
        """Short paper feed for tactile feedback."""
        if self._is_usb:
            self._usb_feed(2)
            return
        try:
            # ESC J n - Feed paper n dots (n/203 inches, ~24 dots = 1 line)
            self._write(b"\x1b\x4a\x02")
        except Exception:
            pass

    def _usb_feed(self, dots: int) -> None:
        """Feed over USB as blank raster rows.

        The printer may still be working through raster rows it has already
        buffered (e.g. right after a cancelled receipt), and it drops ESC J /
        ESC d while it prints them. Blank rows queue behind them instead.
        """
        feed = self._encode_blank_rows(dots)
        try:
            self._write(feed)
        except PrinterTransportError as exc:
            if exc.bytes_written > 0:
                self._owe_raster_bytes(len(feed) - exc.bytes_written)
            logger.debug("USB feed failed", exc_info=True)
        except Exception:
            logger.debug("USB feed failed", exc_info=True)

    def print_qr(
        self,
        data: str,
        size: int = 4,
        error_correction: str = "M",
        fixed_size: bool = False,
    ):
        """Print a QR code using native ESC/POS commands. Buffers for correct print order.

        Args:
            data: The text/URL to encode in the QR code
            size: Module size 1-16 (each module = n dots, default 4)
            error_correction: Error correction level - L(7%), M(15%), Q(25%), H(30%)
            fixed_size: If True, generates QR with fixed version for consistent sizing
        """
        # Safety: prevent unbounded buffer growth
        if len(self.print_buffer) >= self.MAX_BUFFER_SIZE:
            self.flush_buffer()
        # Buffer QR code for proper ordering with text
        self.print_buffer.append(
            (
                "qr",
                {
                    "data": data,
                    "size": size,
                    "ec": error_correction,
                    "fixed": fixed_size,
                },
            )
        )


