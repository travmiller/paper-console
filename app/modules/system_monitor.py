import shutil
import socket
import os
import logging
from datetime import datetime
from typing import Dict, Any
from app.wifi_manager import get_wifi_status
from app.module_registry import register_module
from app.config import format_time
from PIL import Image, ImageDraw
from app.receipt import print_row, print_section, print_top

logger = logging.getLogger(__name__)


BAR_HEIGHT = 14


def _gb(num_bytes: float) -> str:
    return f"{num_bytes / 2**30:.0f} GB"


def _format_uptime(seconds: float) -> str:
    days, rem = divmod(int(seconds), 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    if days:
        return f"{days}d {hours}h"
    return f"{hours}h {minutes}m"


def _print_usage(printer, title: str, used: float, total: float, detail: str) -> None:
    percent = (used / total) * 100 if total > 0 else 0
    print_section(printer, title)
    width = getattr(printer, "PRINTER_WIDTH_DOTS", 384)
    font = getattr(printer, "_get_font", lambda s: None)("bold")
    printer.print_image(
        draw_progress_bar_image(width, BAR_HEIGHT, percent, 100, f"{percent:.0f}%", font)
    )
    printer.print_caption(detail)


def _throttle_warnings() -> list:
    with open("/proc/cpuinfo", "r") as f:
        for line in f.read().splitlines():
            if line.startswith("Throttled"):
                parts = line.split(":")
                if len(parts) != 2:
                    return []
                value = parts[1].strip()
                if not value or value == "0x0":
                    return []
                flags = int(value, 16)
                names = []
                if flags & 0x1:
                    names.append("Low voltage")
                if flags & 0x2:
                    names.append("Speed capped")
                if flags & 0x4:
                    names.append("Throttled")
                return names
    return []


@register_module(
    type_id="system_monitor",
    label="System Monitor",
    description="PC-1's network, storage, memory and temperature",
    icon="desktop",
    offline=True,
    category="utilities",
    config_schema={
        "type": "object",
        "description": 'Network, storage, memory and temperature for this PC-1. Handy for troubleshooting.',
        "properties": {},
    }
)
def format_system_monitor_receipt(
    printer, config: Dict[str, Any] = None, module_name: str = None
):
    """Prints system status information."""

    print_top(printer, module_name or "SYSTEM", icon="cpu")

    # Network
    try:
        hostname = socket.gethostname()
    except Exception:
        logger.debug("Hostname lookup failed in system monitor", exc_info=True)
        hostname = "unknown"

    wifi_status = get_wifi_status()
    print_section(printer, "NETWORK")
    print_row(printer, "Host", hostname)
    print_row(printer, "IP", wifi_status.get("ip") or "No IP")
    print_row(printer, "Wi-Fi", wifi_status.get("ssid") or "Disconnected")

    # Storage
    try:
        total, used, free = shutil.disk_usage("/")
        _print_usage(
            printer, "STORAGE", used, total, f"{_gb(used)} used · {_gb(free)} free"
        )
    except Exception:
        logger.debug("Disk usage probe failed in system monitor", exc_info=True)
        print_section(printer, "STORAGE")
        printer.print_caption("Disk info unavailable")

    # Memory (Linux only)
    try:
        with open("/proc/meminfo", "r") as f:
            meminfo = f.read()
        mem_total = mem_available = 0
        for line in meminfo.splitlines():
            if line.startswith("MemTotal:"):
                mem_total = int(line.split()[1]) * 1024
            elif line.startswith("MemAvailable:"):
                mem_available = int(line.split()[1]) * 1024
        if mem_total > 0:
            mem_used = mem_total - mem_available
            _print_usage(
                printer,
                "MEMORY",
                mem_used,
                mem_total,
                f"{mem_used / 2**30:.1f} of {mem_total / 2**30:.1f} GB used",
            )
    except Exception:
        logger.debug("/proc/meminfo probe failed in system monitor", exc_info=True)

    # System
    rows = []
    try:
        with open("/proc/uptime", "r") as f:
            rows.append(("Uptime", _format_uptime(float(f.readline().split()[0]))))
    except Exception:
        logger.debug("/proc/uptime probe failed in system monitor", exc_info=True)

    try:
        with open("/proc/loadavg", "r") as f:
            rows.append(("Load", f.read().split()[0]))
    except Exception:
        logger.debug("/proc/loadavg probe failed in system monitor", exc_info=True)

    try:
        with open("/sys/class/thermal/thermal_zone0/temp", "r") as f:
            rows.append(("CPU", f"{int(f.read()) / 1000:.1f}°C"))
    except Exception:
        logger.debug("CPU temp probe failed in system monitor", exc_info=True)

    try:
        with open("/proc/stat", "r") as f:
            for line in f:
                if line.startswith("btime"):
                    boot = datetime.fromtimestamp(int(line.split()[1]))
                    rows.append(("Started", f"{boot.strftime('%b')} {boot.day}, {format_time(boot)}"))
                    break
    except Exception:
        logger.debug("Boot time probe failed in system monitor", exc_info=True)

    warnings = []
    try:
        warnings = _throttle_warnings()
    except Exception:
        logger.debug("CPU throttle probe failed in system monitor", exc_info=True)

    if rows or warnings:
        print_section(printer, "SYSTEM")
        for label, value in rows:
            print_row(printer, label, value)
        if warnings:
            printer.print_bold(f"Power: {', '.join(warnings)}")
            printer.print_caption("Try a stronger power supply.")


def draw_progress_bar_image(
    width: int,
    height: int,
    value: float,
    max_value: float,
    label: str,
    font,
) -> Image.Image:
    """Draw an outlined bar with a solid fill and the label to its right.

    Space for the label is measured from "100%" so bars line up, and the image is
    tall enough for the label so it never clips.
    """
    label_width = 0
    text_height = 0
    if label and font:
        bbox = font.getbbox("100%")
        label_width = (bbox[2] - bbox[0]) + 12
        text_height = bbox[3]
    image_height = max(height, text_height + 2)
    bar_width = width - label_width
    bar_top = (image_height - height) // 2

    img = Image.new("1", (width, image_height), 1)
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, bar_top, bar_width - 1, bar_top + height - 1], outline=0, width=2)

    inner = bar_width - 8
    fill_width = 0
    if max_value > 0:
        fill_width = max(0, min(int(value / max_value * inner), inner))
    if fill_width > 0:
        draw.rectangle([4, bar_top + 4, 4 + fill_width - 1, bar_top + height - 5], fill=0)

    if label and font:
        draw.text((width - 4, image_height // 2), label, font=font, fill=0, anchor="rm")

    return img
