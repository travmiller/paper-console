"""CUPS network printer configuration and print-job handling."""

import logging
import platform
import secrets
import subprocess
import threading
from typing import Dict

from app.config import CupsPrinterConfig, PrintWebhookConfig

logger = logging.getLogger(__name__)

CUPS_ADMIN_HELPER = "/usr/local/sbin/pc1-cups-admin"
_status_lock = threading.Lock()
_reconcile_lock = threading.Lock()
_status: Dict[str, str] = {
    "state": "disabled",
    "message": "Computer printing is disabled.",
}


def ensure_token(config: CupsPrinterConfig) -> bool:
    if config.enabled and (not config.token or len(config.token) < 32):
        config.token = secrets.token_urlsafe(32)
        return True
    return False


def mark_reconciliation_pending(config: CupsPrinterConfig) -> None:
    state = "configuring" if config.enabled else "disabling"
    message = (
        "Setting up the network printer on PC-1."
        if config.enabled
        else "Disabling computer printing on PC-1."
    )
    with _status_lock:
        _status.update(state=state, message=message)


def get_status() -> Dict[str, str]:
    with _status_lock:
        return dict(_status)


def reconcile() -> None:
    """Apply saved CUPS settings using the root-owned, no-argument helper."""
    if platform.system() != "Linux":
        _set_status(
            "error",
            "CUPS queue management is available only on a provisioned Linux device.",
        )
        return

    with _reconcile_lock:
        try:
            result = subprocess.run(
                ["sudo", "-n", CUPS_ADMIN_HELPER],
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.exception("CUPS printer setup helper failed to run")
            _set_status("error", f"Could not configure CUPS: {exc}")
            return

        if result.returncode:
            detail = (result.stderr or result.stdout).strip()
            if not detail:
                detail = f"Setup helper exited with status {result.returncode}."
            logger.error("CUPS printer reconciliation failed: %s", detail)
            if (
                "a password is required" in detail.lower()
                or "not in the sudoers file" in detail.lower()
                or "not allowed to execute" in detail.lower()
            ):
                _set_status(
                    "error",
                    "The CUPS helper needs a one-time administrator permission update "
                    "on PC-1. The web app cannot grant root access; update device "
                    "provisioning, then retry.",
                )
                return
            _set_status("error", detail[:500])
            return

        output_lines = (result.stdout or "").strip().splitlines()
        state = output_lines[-1] if output_lines else ""
        if state == "enabled":
            _set_status("ready", "Paper Console is shared on the local network.")
        elif state == "disabled":
            _set_status("disabled", "Computer printing is disabled.")
        else:
            detail = "CUPS helper completed without reporting the printer state."
            logger.error(detail)
            _set_status("error", detail)


def _set_status(state: str, message: str) -> None:
    with _status_lock:
        _status.update(state=state, message=message)


def _begin_print_job(printer, max_print_lines: int) -> None:
    if hasattr(printer, "last_transport_stats"):
        printer.last_transport_stats = {}
    if hasattr(printer, "blip"):
        printer.blip()
    if hasattr(printer, "reset_buffer"):
        printer.reset_buffer(max_print_lines)


def _finish_print_job(printer) -> dict:
    if hasattr(printer, "flush_buffer"):
        printer.flush_buffer()

    stats = getattr(printer, "last_transport_stats", None) or {}
    cancelled = bool(stats.get("cancelled")) or bool(
        getattr(printer, "is_cancel_requested", lambda: False)()
    )
    if cancelled:
        return {"status": "cancelled"}

    result = {"status": "printed"}
    rows = stats.get("height")
    if isinstance(rows, int) and rows > 0:
        result["rows"] = rows
        result["length_mm"] = round(rows / 8)
    return result


def print_markdown_job(printer, markdown: str, max_print_lines: int) -> dict:
    """Print a reflowed document through the normal receipt renderer."""
    from app import receipt_markdown
    from app.modules import print_webhook

    title, body = receipt_markdown.split_title(markdown)
    job = {
        "job_type": "markdown",
        "title": title or "COMPUTER PRINT",
        "text": body,
    }
    config = PrintWebhookConfig(accept_images=True)

    def load_embedded_image(data_uri: str):
        return print_webhook.load_embedded_image_data_uri(
            data_uri,
            max_height=config.max_image_height_dots,
        )

    _begin_print_job(printer, max_print_lines)

    print_webhook.print_parsed_job(
        printer,
        job,
        config,
        "COMPUTER PRINT",
        markdown_image_loader=load_embedded_image,
    )

    return _finish_print_job(printer)


def print_image_job(
    printer,
    image_bytes: bytes,
    content_type: str,
    max_print_lines: int,
) -> dict:
    """Print a validated PNG or JPEG as a raster image on thermal paper."""
    from app import receipt
    from app.modules import print_webhook

    image = print_webhook.load_image_bytes_for_print(image_bytes, content_type)

    _begin_print_job(printer, max_print_lines)
    receipt.print_top(printer, "COMPUTER PRINT", icon="plugs-connected")
    printer.print_image(image)
    return _finish_print_job(printer)
