from fastapi import FastAPI, HTTPException, BackgroundTasks, Depends, Request, Body
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from contextlib import asynccontextmanager
import asyncio
import uuid
import os
import hmac
import hashlib
import json
from typing import Any, Dict, Optional, List
from datetime import datetime, timedelta
from pathlib import Path
from pydantic import BaseModel
import subprocess
import platform
import pytz
import functools
import logging
import re
import shutil
import sys
import time

# Configure logging
LOG_LEVEL_NAME = os.environ.get("PC1_LOG_LEVEL", "WARNING").upper()
LOG_LEVEL = getattr(logging, LOG_LEVEL_NAME, logging.WARNING)

logging.basicConfig(
    level=LOG_LEVEL,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[
        logging.StreamHandler(),  # Console output
    ],
    force=True,
)

# Keep noisy dependency logs quiet on embedded deployments.
for noisy_logger in ("uvicorn.access", "httpx", "urllib3", "asyncio"):
    logging.getLogger(noisy_logger).setLevel(logging.WARNING)

logger = logging.getLogger(__name__)

SEMVER_TAG_RE = re.compile(
    r"^v(?P<major>0|[1-9]\d*)\."
    r"(?P<minor>0|[1-9]\d*)\."
    r"(?P<patch>0|[1-9]\d*)"
    r"(?:-(?P<prerelease>[0-9A-Za-z.-]+))?"
    r"(?:\+[0-9A-Za-z.-]+)?$"
)


def _parse_cors_origins() -> List[str]:
    """
    Parse allowed CORS origins from env.
    Defaults to local/dev origins rather than wildcard.
    """
    raw = os.environ.get("PC1_CORS_ORIGINS", "").strip()
    if raw:
        origins = [o.strip() for o in raw.split(",") if o.strip()]
        if "*" in origins:
            return ["*"]
        return origins
    return [
        "http://localhost",
        "http://localhost:5173",
        "http://localhost:8000",
        "http://127.0.0.1",
        "http://127.0.0.1:5173",
        "http://127.0.0.1:8000",
        "http://pc-1.local",
    ]


from app.auth import (
    require_admin_access,
    get_admin_auth_status,
    verify_admin_password,
    set_admin_session_cookie,
    clear_admin_session_cookie,
)


from app.config import (
    settings,
    Settings,
    save_config,
    load_config,
    WebhookConfig,
    TextConfig,
    CalendarConfig,
    CupsPrinterConfig,
    EmailConfig,
    ModuleInstance,
    ChannelModuleAssignment,
    ChannelConfig,
    ScheduleRule,
    PRINTER_WIDTH,
    current_datetime,
)
from app.schedule_utils import (
    cron_matches_minute,
    humanize_cron,
    legacy_schedule_to_rules,
    next_fire_times,
    normalize_schedule_rules,
)

# Import modules package to trigger auto-discovery and registration
import app.modules  # noqa: F401

# Import module registry for dynamic dispatch
from app.module_registry import (
    get_module as get_module_def,
    get_all_modules,
    list_module_types,
    is_registered,
    validate_module_config,
)

# Legacy imports for modules with special handling (can be removed after full migration)
from app.modules import email_client, webhook, text, calendar, weather, print_webhook
import app.agent_guide as agent_guide_module
import app.print_webhook_service as print_webhook_service
import app.cups_printing as cups_printing

from app.routers import wifi
import app.device_password as device_password
import app.wifi_manager as wifi_manager
import app.hardware as hardware
from app.drivers.printer_serial import PrinterPaperOutError
from app.hardware import (
    printer,
    dial,
    button,
    _is_raspberry_pi,
    try_begin_print_job,
    reserve_hold_action,
    promote_hold_to_print_job,
    request_print_cancel,
    clear_print_reservation,
)
import app.location_lookup as location_lookup
import app.slack_manager as slack_manager
from app import receipt
from app.receipt_notices import print_notice

# --- BACKGROUND TASKS ---

config_lock = asyncio.Lock()


def settings_transaction(endpoint):
    """Run an endpoint that changes settings as one step, saved before it answers.

    Changes are made one at a time under ``config_lock``. The new settings are written
    to disk before the request succeeds; if the write fails, the change is undone and
    the request fails, so PC-1 never reports a change it would lose on restart.
    """

    @functools.wraps(endpoint)
    async def run(*args, **kwargs):
        async with config_lock:
            before = settings.model_copy(deep=True)
            try:
                result = await endpoint(*args, **kwargs)
                write = asyncio.ensure_future(
                    asyncio.to_thread(save_config, settings.model_copy(deep=True))
                )
                try:
                    await asyncio.shield(write)
                except asyncio.CancelledError:
                    # The request was cancelled, but the write can't be: hold the lock
                    # until it ends, so a later change can't be overwritten by it.
                    try:
                        await write
                    except Exception:
                        _install_settings(before)
                    raise
            except HTTPException:
                _install_settings(before)
                raise
            except Exception as exc:
                _install_settings(before)
                logger.exception("Could not save settings; the change was undone")
                raise HTTPException(
                    status_code=500,
                    detail="PC-1 couldn't save that change, so nothing changed. Try again.",
                ) from exc
            return result

    return run


email_polling_task = None
scheduler_task = None
task_monitor_task = None
printer_transport_task = None
PRINTER_TRANSPORT_CHECK_SECONDS = 5.0
SHUTDOWN_PRINT_WAIT_SECONDS = 3.0
SHUTDOWN_CANCEL_WAIT_SECONDS = 1.5
WEATHER_PREFETCH_MIN_LEAD_SECONDS = 120
WEATHER_PREFETCH_MAX_LEAD_SECONDS = 240
WEATHER_PREFETCH_RETRY_SECONDS = 30
_weather_prefetch_state: Dict[str, Dict[str, object]] = {}


def _printer_is_available() -> bool:
    """Best-effort hardware printer availability check."""
    if not printer:
        return False
    checker = getattr(printer, "is_available", None)
    if callable(checker):
        try:
            return bool(checker())
        except Exception:
            logger.debug("Printer availability probe failed", exc_info=True)
            return False
    # Mock drivers generally have no explicit availability method.
    return True


def _read_printer_status() -> Dict[str, object]:
    """Report logical job readiness without sending commands to the printer.

    Serial status queries take the same I/O lock held throughout a receipt.
    Polling it here would block the event loop, including remote cancellation.
    The reservation stays active through transport completion/cancellation.
    """
    with hardware.print_lock:
        hardware.expire_stale_hold_action_locked(time.time())
        print_in_progress = bool(hardware.print_in_progress)
        hold_action_in_progress = bool(hardware.hold_action_in_progress)

    available = (
        not hardware.printer_output_suppressed() and _printer_is_available()
    )
    if not available:
        reason = "unavailable"
    elif print_in_progress:
        reason = "printing"
    elif hold_action_in_progress:
        reason = "hold"
    elif getattr(printer, "paper_out", False) is True:
        # Cached from the last paper query; reading it sends nothing.
        reason = "paper_out"
    else:
        reason = "idle"

    return {
        "ready": reason == "idle",
        "reason": reason,
    }


async def printer_transport_loop():
    """Notice USB hot-plug, unplug and paper reloads between print jobs.

    Without this, a printer that appears after boot is only picked up when a
    job starts, and the status endpoint (which never talks to the printer)
    would keep reporting it unavailable. Runs the blocking work in a thread.
    """
    maintain = getattr(printer, "maintain_transport", None)
    if not callable(maintain):
        return
    while True:
        await asyncio.sleep(PRINTER_TRANSPORT_CHECK_SECONDS)
        with hardware.print_lock:
            busy = hardware.printer_reserved_locked() or hardware.shutting_down
        if busy:
            continue
        try:
            await asyncio.to_thread(maintain)
        except Exception:
            logger.debug("Printer transport upkeep failed", exc_info=True)


async def task_watchdog():
    """Monitor background tasks and restart them if they die unexpectedly."""
    global email_polling_task, scheduler_task

    while True:
        await asyncio.sleep(60)  # Check every minute

        # Silently restart any dead tasks
        if email_polling_task is not None and email_polling_task.done():
            email_polling_task = asyncio.create_task(email_polling_loop())

        if scheduler_task is not None and scheduler_task.done():
            scheduler_task = asyncio.create_task(scheduler_loop())

        # Safety net: retry errored Slack connections and pick up config drift.
        try:
            await slack_manager.reconcile()
        except Exception:
            logger.exception("Slack reconcile failed in watchdog")


async def email_polling_loop():
    """
    Polls for new emails from all email modules at their configured intervals.
    Uses the shortest polling interval among all active email modules.
    """
    while True:
        try:
            # Find all active email modules
            email_modules = []
            min_interval = None

            for module in settings.modules.values():
                if module.type == "email":
                    email_config = EmailConfig(**(module.config or {}))
                    if email_config.auto_print_new:
                        email_modules.append(module)
                        if min_interval is None or email_config.polling_interval < min_interval:
                            min_interval = email_config.polling_interval

            if not email_modules:
                await asyncio.sleep(60)
                continue

            await asyncio.sleep(max(1, min_interval or 60))

            # Check each email module silently
            for module in email_modules:
                try:
                    if not try_begin_print_job(debounce=False):
                        logger.info(
                            "Skipping auto-print email poll for module_id=%s because printer is busy or reserved.",
                            getattr(module, "id", "unknown"),
                        )
                        continue

                    # Run email fetching and printing in thread pool to avoid blocking event loop
                    from concurrent.futures import ThreadPoolExecutor

                    def _fetch_and_print_email():
                        # Fetch emails (blocking IMAP operation)
                        emails = email_client.fetch_emails(module.config)
                        if emails:
                            # Prepare printer for new job
                            if hasattr(printer, "reset_buffer"):
                                max_lines = getattr(settings, "max_print_lines", 200)
                                printer.reset_buffer(max_lines)

                            email_client.format_email_receipt(
                                printer,
                                messages=emails,
                                config=module.config,
                                module_name=module.name,
                            )

                            # Flush to hardware (spacing is built into bitmap)
                            if hasattr(printer, "flush_buffer"):
                                printer.flush_buffer()

                    loop = asyncio.get_event_loop()
                    with ThreadPoolExecutor() as executor:
                        await loop.run_in_executor(executor, _fetch_and_print_email)

                except Exception:
                    logger.exception(
                        "Email polling iteration failed for module_id=%s",
                        getattr(module, "id", "unknown"),
                    )
                finally:
                    clear_print_reservation(clear_hold=False)

        except Exception:
            logger.exception("Email polling loop encountered an unexpected error")
            await asyncio.sleep(60)  # Wait before retrying on error


def _iter_weather_modules_for_channel(channel: Optional[ChannelConfig]) -> List[ModuleInstance]:
    """Return non-interactive weather modules assigned to a channel."""
    if not channel or not getattr(channel, "modules", None):
        return []

    weather_modules: List[ModuleInstance] = []
    for assignment in channel.modules:
        module = settings.modules.get(assignment.module_id)
        if module and module.type == "weather":
            weather_modules.append(module)
    return weather_modules


def _channel_schedule_rules(channel: Optional[ChannelConfig]) -> List[ScheduleRule]:
    """Return active-format schedule rules for a channel.

    Prefers cron `schedule_rules`; falls back to converting any legacy
    HH:MM `schedule` entries so old configs keep working unchanged.
    """
    if not channel:
        return []

    rules = getattr(channel, "schedule_rules", None)
    if rules:
        return list(rules)

    legacy_schedule = getattr(channel, "schedule", None)
    if legacy_schedule:
        try:
            return [ScheduleRule(**rule) for rule in legacy_schedule_to_rules(legacy_schedule)]
        except ValueError:
            logger.warning("Ignoring invalid legacy HH:MM schedule payload", exc_info=True)

    return []


def _channel_enabled_expressions(channel: Optional[ChannelConfig]) -> List[str]:
    """Cron expressions for a channel's enabled schedule rules."""
    return [
        rule.expression
        for rule in _channel_schedule_rules(channel)
        if rule.enabled and rule.expression.strip()
    ]


def _module_enabled_expressions(module: Optional[ModuleInstance]) -> List[str]:
    """Cron expressions for a module's own enabled schedule rules."""
    return [
        rule.expression
        for rule in (getattr(module, "schedule_rules", None) or [])
        if rule.enabled and rule.expression.strip()
    ]


def _channel_module_ids(channel: Optional[ChannelConfig]) -> List[str]:
    """IDs of the modules assigned to a channel."""
    return [assignment.module_id for assignment in (getattr(channel, "modules", None) or [])]


def _schedule_preview_lines(channel: Optional[ChannelConfig], limit: int = 8) -> List[str]:
    """Human-readable schedule lines for printed receipts."""
    lines: List[str] = []
    for rule in _channel_schedule_rules(channel)[:limit]:
        label = humanize_cron(rule.expression, settings.time_format)
        if not rule.enabled:
            label += " (off)"
        lines.append(label)
    return lines


def _weather_prefetch_lead_seconds(module_id: str, scheduled_for: datetime) -> int:
    """Spread prefetch start times across the 2-4 minute warm-up window."""
    window = WEATHER_PREFETCH_MAX_LEAD_SECONDS - WEATHER_PREFETCH_MIN_LEAD_SECONDS
    if window <= 0:
        return WEATHER_PREFETCH_MIN_LEAD_SECONDS

    seed = f"{module_id}:{scheduled_for.strftime('%Y-%m-%dT%H:%M')}"
    digest = hashlib.sha1(seed.encode("utf-8")).digest()
    offset = int.from_bytes(digest[:2], "big") % (window + 1)
    return WEATHER_PREFETCH_MIN_LEAD_SECONDS + offset


def _weather_prefetch_slot_key(module_id: str, scheduled_for: datetime) -> str:
    """Identify one weather module's prefetch work for one scheduled run."""
    return f"{module_id}:{scheduled_for.strftime('%Y-%m-%dT%H:%M')}"


def _cleanup_weather_prefetch_state(now: datetime) -> None:
    """Forget prefetch bookkeeping once a scheduled slot is well in the past."""
    stale_keys = [
        key
        for key, state in _weather_prefetch_state.items()
        if isinstance(state.get("scheduled_for"), datetime)
        and state["scheduled_for"] < (now - timedelta(minutes=15))
    ]
    for key in stale_keys:
        _weather_prefetch_state.pop(key, None)


async def _prefetch_weather_module_for_schedule(
    module: ModuleInstance, scheduled_for: datetime, slot_key: str
) -> None:
    """Warm weather data in a worker thread for an upcoming scheduled print."""
    state = _weather_prefetch_state.setdefault(slot_key, {})
    state["in_flight"] = True
    state["last_attempt_at"] = time.monotonic()

    try:
        result = await asyncio.to_thread(
            weather.prefetch_weather,
            module.config or {},
            module_id=module.id,
        )
        state["success"] = bool(result.get("ok", False))
        if not state["success"]:
            logger.warning(
                "Weather prefetch failed for module_id=%s schedule=%s error=%s",
                module.id,
                scheduled_for.isoformat(timespec="minutes"),
                result.get("error"),
            )
    except Exception:
        state["success"] = False
        logger.exception(
            "Weather prefetch crashed for module_id=%s schedule=%s",
            module.id,
            scheduled_for.isoformat(timespec="minutes"),
        )
    finally:
        state["in_flight"] = False


async def _run_weather_prefetch_cycle(now: datetime) -> None:
    """Warm weather modules that have scheduled prints approaching soon."""
    _cleanup_weather_prefetch_state(now)

    # (weather modules, cron expressions) for every schedule that will print
    # weather: channel schedules, plus weather modules' own schedules.
    scheduled_groups = [
        (_iter_weather_modules_for_channel(channel), _channel_enabled_expressions(channel))
        for channel in settings.channels.values()
    ]
    scheduled_groups.extend(
        ([module], _module_enabled_expressions(module))
        for module in settings.modules.values()
        if module.type == "weather"
    )

    for weather_modules, expressions in scheduled_groups:
        if not weather_modules or not expressions:
            continue

        for scheduled_for in next_fire_times(
            expressions, now, WEATHER_PREFETCH_MAX_LEAD_SECONDS
        ):
            seconds_until = (scheduled_for - now).total_seconds()
            if seconds_until <= 0:
                continue

            for module in weather_modules:
                slot_key = _weather_prefetch_slot_key(module.id, scheduled_for)
                state = _weather_prefetch_state.setdefault(
                    slot_key,
                    {
                        "scheduled_for": scheduled_for,
                        "in_flight": False,
                        "success": False,
                        "last_attempt_at": None,
                    },
                )
                lead_seconds = _weather_prefetch_lead_seconds(module.id, scheduled_for)
                prefetch_at = scheduled_for - timedelta(seconds=lead_seconds)
                if now < prefetch_at or state.get("success") or state.get("in_flight"):
                    continue

                last_attempt_at = state.get("last_attempt_at")
                if isinstance(last_attempt_at, (int, float)):
                    if (time.monotonic() - last_attempt_at) < WEATHER_PREFETCH_RETRY_SECONDS:
                        continue

                state["in_flight"] = True
                state["last_attempt_at"] = time.monotonic()
                asyncio.create_task(
                    _prefetch_weather_module_for_schedule(module, scheduled_for, slot_key)
                )


def _cron_due(expression: str, now: datetime, label: str) -> bool:
    """True when a cron rule matches this minute; invalid rules are logged and skipped."""
    try:
        return cron_matches_minute(expression, now)
    except Exception:
        logger.warning("Skipping invalid cron rule for %s: '%s'", label, expression)
        return False


async def scheduler_loop():
    """
    Evaluate channel and module cron schedules once per minute.

    Channels run first. A module whose own schedule is due in the same minute
    is skipped if a channel containing it has just printed, so it never
    prints twice for one minute.

    `current_datetime()` already returns time in the configured device
    timezone, so cron expressions are matched against local wall-clock time.
    """
    last_run_minute = ""

    while True:
        try:
            await asyncio.sleep(10)

            now = current_datetime()
            await _run_weather_prefetch_cycle(now)
            current_time = now.strftime("%Y-%m-%d %H:%M")

            # Evaluate each minute exactly once.
            if current_time == last_run_minute:
                continue

            last_run_minute = current_time

            printed_module_ids = set()

            for pos, channel in settings.channels.items():
                for expression in _channel_enabled_expressions(channel):
                    if not _cron_due(expression, now, f"channel {pos}"):
                        continue

                    logger.info(
                        "Cron due for channel %s at %s: %s",
                        pos,
                        current_time,
                        expression,
                    )

                    if not try_begin_print_job(debounce=False):
                        logger.info(
                            "Skipping scheduled print for channel %s because printer is busy or reserved.",
                            pos,
                        )
                        continue

                    await trigger_channel(pos, scheduled=True)
                    printed_module_ids.update(_channel_module_ids(channel))
                    break  # One print per channel per minute is enough.

            for module_id, module in list(settings.modules.items()):
                if module_id in printed_module_ids:
                    continue

                for expression in _module_enabled_expressions(module):
                    if not _cron_due(expression, now, f"module {module_id}"):
                        continue

                    logger.info(
                        "Cron due for module %s at %s: %s",
                        module_id,
                        current_time,
                        expression,
                    )

                    if not try_begin_print_job(debounce=False):
                        logger.info(
                            "Skipping scheduled print for module %s because printer is busy or reserved.",
                            module_id,
                        )
                        break

                    await print_module_direct(module_id, scheduled=True)
                    break  # One print per module per minute is enough.

        except Exception:
            logger.exception("Scheduler loop encountered an unexpected error")
            await asyncio.sleep(60)


# --- HARDWARE CALLBACKS ---

# Print state tracking lives in app.hardware so any producer (button,
# scheduler, email polling, webhooks, Slack) can share the same reservation.

global_loop = None


def on_button_press_threadsafe():
    """Callback that schedules the trigger on the main event loop."""
    global global_loop

    if not try_begin_print_job(debounce=True):
        return

    try:
        if global_loop and global_loop.is_running():
            # Check for selection mode (adventure game, quick actions, etc.)
            from app.selection_mode import is_selection_mode_active

            if is_selection_mode_active():
                # In selection mode: use dial position as choice input
                position = dial.read_position()
                asyncio.run_coroutine_threadsafe(
                    handle_selection_async(position), global_loop
                )
            else:
                # Normal mode: trigger the current channel
                asyncio.run_coroutine_threadsafe(trigger_current_channel(), global_loop)
        else:
            # Loop not running, reset flag
            clear_print_reservation(clear_hold=False)
    except Exception:
        # Failed to schedule, reset flag
        clear_print_reservation(clear_hold=False)


async def handle_selection_async(dial_position: int):
    """
    Async wrapper to handle selection mode input.
    Runs blocking operations in a thread pool.
    """
    from concurrent.futures import ThreadPoolExecutor
    from app.selection_mode import can_handle_selection, handle_selection

    def _do_selection():
        # Tactile feedback only for active choices; empty slots stay silent.
        if can_handle_selection(dial_position) and hasattr(printer, "blip"):
            printer.blip()
        handle_selection(dial_position)

    try:
        loop = asyncio.get_event_loop()
        with ThreadPoolExecutor() as executor:
            await loop.run_in_executor(executor, _do_selection)
    finally:
        # Always mark print as complete
        clear_print_reservation(clear_hold=False)


def on_button_long_press_threadsafe():
    """Callback for long press (3 seconds) - opens quick actions menu."""
    global global_loop

    if not promote_hold_to_print_job() and not try_begin_print_job(debounce=False):
        return

    try:
        if global_loop and global_loop.is_running():
            asyncio.run_coroutine_threadsafe(long_press_menu_trigger(), global_loop)
        else:
            clear_print_reservation()
    except Exception:
        clear_print_reservation()


def on_button_long_press_ready_threadsafe():
    """Callback fired at 3s hold threshold to signal 'you can release now'."""
    try:
        # While a receipt is active, the same three-second gesture cancels it.
        # Returning True tells the button driver not to open Quick Actions when
        # this press is released (or escalate it to factory reset at 15s).
        if request_print_cancel():
            return True

        if not reserve_hold_action():
            return False
        # Half-line tactile feed cue.
        if hasattr(printer, "feed_dots"):
            printer.feed_dots(12)
        elif hasattr(printer, "blip"):
            printer.blip()
    except Exception:
        logger.debug("Long-press ready tactile cue failed", exc_info=True)
    return False


def _print_channel_config_summary(position: int):
    """Print a summary of the currently selected channel configuration."""
    if hasattr(printer, "reset_buffer"):
        max_lines = getattr(settings, "max_print_lines", 200)
        printer.reset_buffer(max_lines)

    receipt.print_top(printer, f"Channel {position}", icon="list")

    channel = settings.channels.get(position)
    if not channel or not channel.modules:
        printer.print_body("This channel is empty.")
        printer.print_caption("Use web settings to add modules.")
    else:
        sorted_assignments = sorted(channel.modules, key=lambda m: m.order)
        receipt.print_section(printer, "Modules", first=True)
        for idx, assignment in enumerate(sorted_assignments, start=1):
            module = settings.modules.get(assignment.module_id)
            module_name = module.name if module else "(missing module)"
            if idx > 1:
                receipt.space(printer, 4)
            receipt.print_numbered(printer, idx, module_name)

        receipt.print_section(printer, "Schedule")
        schedule_lines = _schedule_preview_lines(channel, limit=8)
        if schedule_lines:
            for schedule_line in schedule_lines:
                printer.print_body(schedule_line)
            total_rules = len(_channel_schedule_rules(channel))
            if total_rules > len(schedule_lines):
                printer.print_caption(f"+{total_rules - len(schedule_lines)} more")
        else:
            printer.print_caption("None")

    receipt.print_footer(printer, "Visit http://pc-1.local to edit this channel.")

    if hasattr(printer, "flush_buffer"):
        printer.flush_buffer()


def _write_channel_rows(configured_settings) -> None:
    """Each dial position with the modules on it, numbered 1 to 8."""
    for channel_num in range(1, 9):
        channel = configured_settings.channels.get(channel_num)
        names = []
        if channel and channel.modules:
            for assignment in sorted(channel.modules, key=lambda m: m.order):
                module = configured_settings.modules.get(assignment.module_id)
                if module:
                    names.append(module.name)
        if names:
            receipt.print_numbered(printer, channel_num, " + ".join(names))
        else:
            receipt.print_numbered(printer, channel_num, [("Empty", "caption")])
        if channel_num < 8:
            receipt.space(printer, 4)


def _write_channel_overview_compact():
    """Write all channel assignments in a compact format (no reset/flush)."""
    receipt.print_top(printer, "Channels", icon="list")
    _write_channel_rows(settings)


def _write_long_press_menu_compact(position: int):
    """Write long-press quick action menu in compact format (no reset/flush)."""
    receipt.print_top(printer, "Quick actions", icon="settings", tag=f"DIAL {position}")
    receipt.print_choices(
        printer,
        [
            (1, "Table of contents"),
            (2, "System monitor"),
            (3, "Reprint setup instructions"),
            (4, "Reset Wi-Fi"),
            (5, "Reset factory settings"),
        ],
    )
    receipt.print_divider(printer)
    receipt.print_choice(printer, 8, "Cancel")
    receipt.print_caption(printer, "Turn the dial, press the button")


def _print_system_monitor():
    """Print system monitor receipt (single-shot)."""
    if hasattr(printer, "reset_buffer"):
        max_lines = getattr(settings, "max_print_lines", 200)
        printer.reset_buffer(max_lines)
    from app.modules.system_monitor import format_system_monitor_receipt

    format_system_monitor_receipt(printer, {}, "SYSTEM MONITOR")
    if hasattr(printer, "flush_buffer"):
        printer.flush_buffer()


def _print_current_channel_and_menu(position: int):
    """Print current channel details + quick menu in one print job."""
    if hasattr(printer, "reset_buffer"):
        max_lines = getattr(settings, "max_print_lines", 200)
        printer.reset_buffer(max_lines)
    channel = settings.channels.get(position)

    receipt.print_top(printer, f"Channel {position}", icon="list")
    if not channel or not channel.modules:
        printer.print_body("This channel is empty.")
        printer.print_caption("Use web settings to add modules.")
    else:
        sorted_assignments = sorted(channel.modules, key=lambda m: m.order)
        for idx, assignment in enumerate(sorted_assignments, start=1):
            module = settings.modules.get(assignment.module_id)
            module_name = module.name if module else "(missing module)"
            if idx > 1:
                receipt.space(printer, 4)
            receipt.print_numbered(printer, idx, module_name)
        schedule_lines = _schedule_preview_lines(channel, limit=2)
        if schedule_lines:
            printer.print_caption("Schedule: " + "; ".join(schedule_lines))
            total_rules = len(_channel_schedule_rules(channel))
            if total_rules > len(schedule_lines):
                printer.print_caption(f"+{total_rules - len(schedule_lines)} more rules")
        else:
            printer.print_caption("Schedule: none")
    receipt.space(printer, 16)

    _write_long_press_menu_compact(position)
    if hasattr(printer, "flush_buffer"):
        printer.flush_buffer()


def _print_channel_overview():
    """Print all channel assignments (compact view)."""
    if hasattr(printer, "reset_buffer"):
        max_lines = getattr(settings, "max_print_lines", 200)
        printer.reset_buffer(max_lines)
    _write_channel_overview_compact()

    if hasattr(printer, "flush_buffer"):
        printer.flush_buffer()


def _print_long_press_menu(position: int):
    """Print long-press quick action menu."""
    if hasattr(printer, "reset_buffer"):
        max_lines = getattr(settings, "max_print_lines", 200)
        printer.reset_buffer(max_lines)
    _write_long_press_menu_compact(position)

    if hasattr(printer, "flush_buffer"):
        printer.flush_buffer()


def _confirm_quick_factory_reset(printer, module_id: str):
    """Show the Quick Actions factory reset confirmation receipt."""
    from app.selection_mode import enter_selection_mode, exit_selection_mode

    receipt.print_top(printer, "Factory reset", icon="alert")
    print_notice(
        printer,
        "This deletes ALL settings and reboots.",
        "Wi-Fi passwords, module settings and channels will be erased.",
    )
    receipt.print_section(printer, "Are you sure?")
    receipt.print_choice(printer, 1, "Yes, reset everything")
    receipt.print_divider(printer)
    receipt.print_choice(printer, 8, "Cancel")
    receipt.print_caption(printer, "Turn the dial, press the button")

    if hasattr(printer, "flush_buffer"):
        printer.flush_buffer()

    def _handle_reset_confirmation(dial_position: int):
        from app.hardware import printer as hw_printer

        exit_selection_mode()
        if dial_position == 1:
            _do_quick_factory_reset(hw_printer)
            return

        if hasattr(hw_printer, "reset_buffer"):
            hw_printer.reset_buffer()

        receipt.print_top(hw_printer, "Quick actions", icon="settings")
        hw_printer.print_body("Factory reset cancelled.")

        if hasattr(hw_printer, "flush_buffer"):
            hw_printer.flush_buffer()

    enter_selection_mode(
        _handle_reset_confirmation,
        f"{module_id}-reset-confirm",
        valid_positions={1, 8},
    )


def _do_quick_factory_reset(printer):
    """Perform a confirmed factory reset from Quick Actions."""
    from app.factory_reset import perform_factory_reset
    from app.utils import print_setup_instructions_sync

    receipt.print_top(printer, "Resetting...", icon="alert")
    printer.print_body("Clearing all settings. PC-1 will restart.")

    if hasattr(printer, "flush_buffer"):
        printer.flush_buffer()

    result = perform_factory_reset()
    if not result.get("reboot_requested", False):
        logger.error(
            "Factory reset from Quick Actions failed to request reboot: %s",
            "; ".join(result.get("errors", [])),
        )
        try:
            if wifi_manager.start_ap_mode(retries=2):
                print_setup_instructions_sync()
                if hasattr(printer, "reset_buffer"):
                    printer.reset_buffer()
                receipt.print_top(printer, "Reset complete", icon="check")
                printer.print_body("PC-1 couldn't restart, so it started setup mode instead.")
                printer.print_bold("Connect to PC-1-Setup-XXXX")
                printer.print_caption("Then open: http://10.42.0.1")
                if hasattr(printer, "flush_buffer"):
                    printer.flush_buffer()
        except Exception:
            logger.exception("Factory reset fallback AP-mode recovery failed")


async def long_press_menu_trigger():
    """Long-press flow: open quick action menu and enter selection mode."""
    from concurrent.futures import ThreadPoolExecutor
    from app.selection_mode import enter_selection_mode, exit_selection_mode

    # Cancel any existing interactive mode before opening quick actions
    exit_selection_mode()

    position = dial.read_position()

    def _initial_print():
        # Print quick actions menu only (no auto-TOC print).
        _print_long_press_menu(position)

    try:
        loop = asyncio.get_event_loop()
        with ThreadPoolExecutor() as executor:
            await loop.run_in_executor(executor, _initial_print)
    except Exception:
        logger.exception("Failed to render long-press menu")
        clear_print_reservation(clear_hold=False)
        return

    def _handle_quick_action(dial_position: int):
        from app.selection_mode import exit_selection_mode
        from app.hardware import printer as hw_printer

        if dial_position == 8:
            exit_selection_mode()
            if hasattr(hw_printer, "reset_buffer"):
                hw_printer.reset_buffer()
            receipt.print_top(hw_printer, "Cancelled", icon="x")
            if hasattr(hw_printer, "flush_buffer"):
                hw_printer.flush_buffer()
            return

        if dial_position == 1:
            exit_selection_mode()
            _print_channel_overview()
            return

        if dial_position == 2:
            exit_selection_mode()
            _print_system_monitor()
            return

        if dial_position == 3:
            exit_selection_mode()
            from app.utils import print_setup_instructions_sync

            print_setup_instructions_sync()
            return

        if dial_position == 4:
            exit_selection_mode()
            if global_loop and global_loop.is_running():
                asyncio.run_coroutine_threadsafe(manual_ap_mode_trigger(), global_loop)
            return

        if dial_position == 5:
            exit_selection_mode()
            try:
                _confirm_quick_factory_reset(hw_printer, "quick-factory-reset")
            except Exception:
                logger.exception("Failed to open factory reset confirmation")
            return

        # Empty dial slots are ignored to avoid wasting paper.
        return

    quick_actions_id = f"quick-actions-{position}"
    if hasattr(button, "drain_pending_events"):
        button.drain_pending_events()
    enter_selection_mode(
        _handle_quick_action,
        quick_actions_id,
        valid_positions={1, 2, 3, 4, 5, 8},
    )
    # Release lock only after quick-actions selection mode is fully active.
    clear_print_reservation(clear_hold=False)

    async def _auto_exit_quick_actions_after_timeout(module_id: str):
        """Auto-exit quick actions if no selection is made within timeout."""
        from app.selection_mode import is_selection_mode_active, get_current_module_id

        await asyncio.sleep(120)

        if not is_selection_mode_active():
            return
        if get_current_module_id() != module_id:
            return

        # Still in this quick-actions session after timeout: exit with a brief hint.
        exit_selection_mode()
        from app.hardware import printer as hw_printer

        if hasattr(hw_printer, "reset_buffer"):
            max_lines = getattr(settings, "max_print_lines", 200)
            hw_printer.reset_buffer(max_lines)
        receipt.print_top(hw_printer, "Quick actions", icon="settings")
        hw_printer.print_body("No action selected. The menu closed after 2 minutes.")
        if hasattr(hw_printer, "flush_buffer"):
            hw_printer.flush_buffer()

    asyncio.create_task(_auto_exit_quick_actions_after_timeout(quick_actions_id))


from app.utils import print_setup_instructions_sync, print_setup_wifi_access_details


async def print_setup_instructions():
    """Prints the WiFi setup instructions.
    Runs blocking printer operations in a thread pool to avoid blocking the event loop.
    """
    from concurrent.futures import ThreadPoolExecutor
    from app.selection_mode import exit_selection_mode

    # Cancel any active interactive mode
    exit_selection_mode()

    try:
        # Run blocking printer operations in thread pool to avoid blocking event loop
        loop = asyncio.get_event_loop()
        with ThreadPoolExecutor() as executor:
            await loop.run_in_executor(executor, print_setup_instructions_sync)
    except Exception as e:
        logger.error(f"Error in print_setup_instructions: {e}", exc_info=True)


def _get_welcome_marker_path() -> str:
    """Get path to the welcome message marker file."""
    import app.config as config_module

    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(config_module.__file__)))
    return os.path.join(base_dir, ".welcome_printed")


async def check_first_boot():
    """Check if this is first boot and print welcome message.
    Runs blocking printer operations in a thread pool to avoid blocking the event loop.
    """
    marker_path = _get_welcome_marker_path()
    from concurrent.futures import ThreadPoolExecutor
    from app.selection_mode import exit_selection_mode

    # Cancel any active interactive mode
    exit_selection_mode()

    # Wait for printer to be ready (applies to all boots)
    await asyncio.sleep(2)

    # Check if marker exists first (this is fast, doesn't need thread pool)
    is_first_boot = not os.path.exists(marker_path)

    def _do_print():
        """Synchronous function that does the actual printing work."""
        try:
            # Force hardware printer into a clean baseline before startup receipts.
            if hasattr(printer, "clear_hardware_buffer"):
                printer.clear_hardware_buffer()
            if hasattr(printer, "reset_buffer"):
                printer.reset_buffer()

            # If marker exists, just print ready message
            if not is_first_boot:
                # Visual header with inline icon (no feed before - content starts immediately)
                receipt.print_top(printer, "System ready", icon="check")
                receipt.print_section(printer, "Channels", first=True)

                import app.config as config_module

                _write_channel_rows(config_module.settings)

                # Flush buffer (spacing is built into bitmap)
                if hasattr(printer, "flush_buffer"):
                    printer.flush_buffer()
                return
            else:
                # First boot! Print welcome message
                ssid = wifi_manager.get_ap_ssid()
                ap_password = wifi_manager.get_ap_password()

                receipt.print_top(printer, "Welcome", icon="home")
                receipt.print_headline(printer, "PC-1 Paper Console", size=22, space_after=2)
                printer.print_body("Your little printer for weather, puzzles, news and more.")

                receipt.print_section(printer, "Set up in 3 steps")
                receipt.print_numbered(printer, 1, [("On your phone or computer, join PC-1's Wi-Fi:", "body")])
                print_setup_wifi_access_details(printer, ssid=ssid, password=ap_password)
                receipt.print_numbered(
                    printer, 2, [("In your browser, open http://10.42.0.1 (or http://pc-1.local).", "body")]
                )
                receipt.space(printer, 6)
                receipt.print_numbered(
                    printer, 3, [("Pick your home Wi-Fi and enter its password. PC-1 will remember it.", "body")]
                )

                receipt.print_section(printer, "After setup")
                printer.print_body("Turn the dial to pick a channel, then press the button to print.")
                receipt.space(printer, 8)
                _write_channel_rows(settings)
                receipt.space(printer, 6)
                printer.print_caption("Change channels any time at http://pc-1.local.")

                receipt.print_section(printer, "Quick help")
                receipt.print_rows(printer, [("Hold 3s", "Quick actions"), ("Hold 15s", "Reset everything")])

                # Flush buffer to print (spacing is built into bitmap)
                if hasattr(printer, "flush_buffer"):
                    printer.flush_buffer()

                # Create marker file so we don't print again
                try:
                    with open(marker_path, "w") as f:
                        f.write("1")
                except Exception:
                    logger.warning(
                        "Could not write first-boot marker file at %s",
                        marker_path,
                        exc_info=True,
                    )
        except Exception as e:
            logger.error(f"System Ready print error: {e}", exc_info=True)

    try:
        # Run blocking printer operations in thread pool to avoid blocking event loop
        loop = asyncio.get_event_loop()
        with ThreadPoolExecutor() as executor:
            await loop.run_in_executor(executor, _do_print)
    except Exception as e:
        logger.error(f"Error in check_first_boot: {e}", exc_info=True)


async def check_wifi_startup():
    """Check WiFi status on startup and enter AP mode if needed."""
    startup_was_first_boot = not os.path.exists(_get_welcome_marker_path())

    # Give system time to connect to saved WiFi
    await asyncio.sleep(10)

    status = wifi_manager.get_wifi_status()

    if not status["connected"] and status["mode"] != "ap":
        success = wifi_manager.start_ap_mode(retries=3)

        if success:
            await asyncio.sleep(5)
            # Skip only if the welcome receipt (which has the setup steps)
            # actually printed; it is not marked printed when it failed.
            if startup_was_first_boot and os.path.exists(_get_welcome_marker_path()):
                logger.info(
                    "Skipping duplicate startup setup receipt because first-boot receipt already includes setup instructions."
                )
                return
            await print_setup_instructions()
        else:
            # Schedule periodic retry in the background
            asyncio.create_task(periodic_wifi_recovery())


async def periodic_wifi_recovery():
    """Periodically check if we need to recover WiFi/AP mode. Runs forever until success."""
    retry_interval = 300  # 5 minutes

    while True:
        await asyncio.sleep(retry_interval)

        status = wifi_manager.get_wifi_status()

        # Exit if we have connectivity
        if status["connected"] or status["mode"] == "ap":
            return

        # Try to start AP mode
        success = wifi_manager.start_ap_mode(retries=2)
        if success:
            await asyncio.sleep(5)
            await print_setup_instructions()
            return


async def manual_ap_mode_trigger():
    """Manually trigger AP mode."""
    logger.info("Manual AP mode trigger initiated")

    from app.selection_mode import exit_selection_mode

    exit_selection_mode()

    # Print instructions BEFORE switching network mode
    await print_setup_instructions()

    # Give a small delay for the printer buffer to flush/finish
    await asyncio.sleep(2)

    logger.info("Starting AP mode...")
    success = wifi_manager.start_ap_mode()

    if success:
        logger.info("AP mode started successfully")
    else:
        logger.error("AP mode failed to start - check wifi_ap_nmcli.sh script")


async def factory_reset_trigger():
    """Factory reset (button hold 15+ seconds) - deletes config and reboots.
    Runs blocking printer operations in a thread pool to avoid blocking the event loop.
    """
    from concurrent.futures import ThreadPoolExecutor
    from app.selection_mode import exit_selection_mode
    from app.factory_reset import perform_factory_reset

    exit_selection_mode()

    def _print_reset_message():
        # Start from a clean transport state before sending reset notice.
        if hasattr(printer, "clear_hardware_buffer"):
            printer.clear_hardware_buffer()
        # Reset printer buffer
        if hasattr(printer, "reset_buffer"):
            printer.reset_buffer()

        # Print factory reset message
        printer.feed(1)
        printer.print_text("=" * 32)
        printer.print_text("")
        printer.print_text("     FACTORY RESET")
        printer.print_text("")
        printer.print_text("  All settings will be")
        printer.print_text("  cleared. Device will")
        printer.print_text("  reboot in setup mode.")
        printer.print_text("")
        printer.print_text("=" * 32)
        printer.feed(2)

        # Flush buffer to print (spacing is built into bitmap)
        if hasattr(printer, "flush_buffer"):
            printer.flush_buffer()

    try:
        # Run blocking printer operations in thread pool to avoid blocking event loop
        try:
            loop = asyncio.get_event_loop()
            with ThreadPoolExecutor() as executor:
                await loop.run_in_executor(executor, _print_reset_message)
        except Exception:
            logger.warning(
                "Factory reset pre-reboot receipt failed to print",
                exc_info=True,
            )  # Continue reset flow even if print fails

        # Wait for print to complete
        await asyncio.sleep(3)

        reset_result = perform_factory_reset()
        if not reset_result.get("reboot_requested", False):
            logger.error(
                "Factory reset finished but reboot could not be requested: %s",
                "; ".join(reset_result.get("errors", [])),
            )
            # Fallback: try to make the device recoverable without reboot.
            try:
                if wifi_manager.start_ap_mode(retries=2):
                    await asyncio.sleep(1)
                    await print_setup_instructions()
            except Exception:
                logger.exception("Factory reset fallback AP-mode recovery failed")
    finally:
        clear_print_reservation()


def on_factory_reset_threadsafe():
    """Callback for factory reset press (15+ seconds)."""
    global global_loop
    if not promote_hold_to_print_job() and not try_begin_print_job(debounce=False):
        logger.info("Ignoring factory reset hold because printer is already busy.")
        return

    if global_loop and global_loop.is_running():
        asyncio.run_coroutine_threadsafe(factory_reset_trigger(), global_loop)
    else:
        clear_print_reservation()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown events."""
    global email_polling_task, scheduler_task, task_monitor_task, global_loop
    global printer_transport_task
    from concurrent.futures import ThreadPoolExecutor

    # Capture the running loop
    global_loop = asyncio.get_running_loop()

    if cups_printing.ensure_token(settings.cups_printer):
        await asyncio.to_thread(save_config, settings.model_copy(deep=True))

    if settings.cups_printer.enabled or (
        platform.system() == "Linux"
        and os.path.isfile(cups_printing.CUPS_ADMIN_HELPER)
    ):
        cups_printing.mark_reconciliation_pending(settings.cups_printer)
        asyncio.create_task(asyncio.to_thread(cups_printing.reconcile))

    admin_auth = get_admin_auth_status()
    logger.info("Settings auth mode: %s", admin_auth["auth_mode"])

    # Clear printer hardware buffer first to prevent startup garbage
    # Run in thread pool to avoid blocking event loop
    def _init_printer():
        if hasattr(printer, "clear_hardware_buffer"):
            printer.clear_hardware_buffer()

    try:
        loop = asyncio.get_event_loop()
        with ThreadPoolExecutor() as executor:
            await loop.run_in_executor(executor, _init_printer)
    except Exception:
        logger.exception(
            "Printer startup initialization failed (continuing without blocking startup)"
        )
    if _is_raspberry_pi and not _printer_is_available():
        logger.warning(
            "Printer driver is unavailable at startup; hardware printing may fail until serial is restored."
        )

    if platform.system() == "Linux":
        try:
            _repair_wifi_power_save_persistence()
        except Exception:
            logger.exception("WiFi powersave persistence repair failed at startup")

    # Move Adventure saves out of app/ so the next update can't take them.
    try:
        from app.modules.adventure import migrate_legacy_saves

        migrate_legacy_saves()
    except Exception:
        logger.exception("Adventure save migration failed at startup")

    # Check for first boot and print welcome message
    asyncio.create_task(check_first_boot())

    # Check WiFi and start AP mode if needed
    asyncio.create_task(check_wifi_startup())

    # Start background tasks
    email_polling_task = asyncio.create_task(email_polling_loop())
    scheduler_task = asyncio.create_task(scheduler_loop())
    task_monitor_task = asyncio.create_task(task_watchdog())
    printer_transport_task = asyncio.create_task(printer_transport_loop())

    # Connect Slack workspaces for any configured Slack modules.
    slack_manager.init_runtime(trigger_channel)
    asyncio.create_task(slack_manager.reconcile())

    # Initialize Main Button Callbacks
    # Short press = Print
    button.set_callback(on_button_press_threadsafe)
    # Long press (3s) = Quick actions menu
    button.set_long_press_callback(on_button_long_press_threadsafe)
    # Long-press threshold reached (3s) = tactile cue
    if hasattr(button, "set_long_press_ready_callback"):
        button.set_long_press_ready_callback(on_button_long_press_ready_threadsafe)
    # Factory reset (15s) = Factory Reset
    button.set_factory_reset_callback(on_factory_reset_threadsafe)

    yield

    # Shutdown - refuse new print jobs and let an active receipt finish before
    # the transport is closed, so close() cannot race a reconnect.
    # The whole stop must fit in the service's TimeoutStopSec (10 s): wait
    # briefly, then cancel the receipt at its next strip boundary.
    try:
        if not await asyncio.to_thread(hardware.begin_shutdown, SHUTDOWN_PRINT_WAIT_SECONDS):
            request_print_cancel()
            await asyncio.to_thread(hardware.begin_shutdown, SHUTDOWN_CANCEL_WAIT_SECONDS)
    except Exception:
        logger.exception("Waiting for the active print job failed")

    # Cancel all background tasks
    for task in [email_polling_task, scheduler_task, task_monitor_task, printer_transport_task]:
        if task:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.exception("Background task shutdown failed")

    try:
        await slack_manager.shutdown()
    except Exception:
        logger.exception("Slack shutdown failed")

    # Cleanup hardware drivers. close() takes the printer I/O lock and
    # disables reconnects; run it off the event loop.
    if hasattr(printer, "close"):
        try:
            await asyncio.to_thread(printer.close)
        except Exception:
            logger.exception("Printer close failed")
    if hasattr(dial, "cleanup"):
        dial.cleanup()
    if hasattr(button, "cleanup"):
        button.cleanup()


app = FastAPI(
    title="PC-1 (Paper Console 1)",
    description="Backend API for the PC-1 offline news printer.",
    version="0.1.0",
    lifespan=lifespan,
)

# Allow Frontend (React) to talk to Backend
app.add_middleware(
    CORSMiddleware,
    allow_origins=_parse_cors_origins(),
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include WiFi router
app.include_router(wifi.router)


# --- CORE API ---


@app.get("/api/system/status")
async def read_root():
    pos = dial.read_position()
    channel = settings.channels.get(pos)
    module_info = "unknown"
    if channel:
        if channel.modules:
            module_info = f"{len(channel.modules)} module(s)"
        elif channel.type:
            module_info = channel.type

    return {
        "status": "online",
        "app": "PC-1",
        "version": "v1.0",
        "configured_timezone": settings.timezone,
        "current_channel": pos,
        "current_module": module_info,
    }


@app.get("/api/printer/status")
async def get_printer_status():
    """Return advisory job readiness, not physical health or a job reservation."""
    return _read_printer_status()


@app.get("/api/cups/status", dependencies=[Depends(require_admin_access)])
async def get_cups_printer_status():
    return {
        "enabled": settings.cups_printer.enabled,
        **cups_printing.get_status(),
    }


_CUPS_PRINT_WAIT_SECONDS = 50.0
_cups_print_wait_tasks = set()


async def _run_cups_print_job(markdown: str) -> dict:
    try:
        result = await asyncio.to_thread(
            cups_printing.print_markdown_job,
            printer,
            markdown,
            settings.max_print_lines,
        )
    except PrinterPaperOutError as exc:
        logger.warning("Computer print job stopped because the printer is out of paper")
        result = {"status": "paper_out", "partial": exc.bytes_written > 0}
    except Exception as exc:
        logger.exception("Computer print job failed")
        result = {"status": "error", "detail": str(exc) or type(exc).__name__}
    finally:
        clear_print_reservation(clear_hold=False)
    if not isinstance(result, dict):
        result = {"status": "error", "detail": "Unexpected print result"}
    return result


async def _run_cups_image_print_job(image_bytes: bytes, content_type: str) -> dict:
    try:
        result = await asyncio.to_thread(
            cups_printing.print_image_job,
            printer,
            image_bytes,
            content_type,
            settings.max_print_lines,
        )
    except PrinterPaperOutError as exc:
        logger.warning("Computer image print stopped because the printer is out of paper")
        result = {"status": "paper_out", "partial": exc.bytes_written > 0}
    except ValueError as exc:
        logger.warning("Computer image print rejected: %s", exc)
        result = {"status": "invalid_image", "detail": str(exc)}
    except Exception as exc:
        logger.exception("Computer image print failed")
        result = {"status": "error", "detail": str(exc) or type(exc).__name__}
    finally:
        clear_print_reservation(clear_hold=False)
    if not isinstance(result, dict):
        result = {"status": "error", "detail": "Unexpected print result"}
    return result


@app.post("/api/printer/cups")
async def receive_cups_print(request: Request):
    """Receive a CUPS Markdown document or raw image and print it as a receipt."""
    cups_config = settings.cups_printer
    auth_header = (request.headers.get("authorization") or "").strip()
    bearer_token = (
        auth_header[7:].strip()
        if auth_header.lower().startswith("bearer ")
        else ""
    )
    if not cups_config.enabled or not cups_config.token:
        raise HTTPException(status_code=503, detail="Computer printing is disabled")
    if not hmac.compare_digest(bearer_token, cups_config.token):
        raise HTTPException(status_code=401, detail="Invalid CUPS printer token")
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type == "text/markdown":
        body = await print_webhook_service.read_limited_request_body(
            request,
            max_bytes=2 * 1024 * 1024,
        )
        try:
            markdown = body.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise HTTPException(
                status_code=400,
                detail="Print job must be UTF-8 Markdown",
            ) from exc
        job_payload: str | tuple[bytes, str] = markdown
    elif content_type in ("image/png", "image/jpeg"):
        image_bytes = await print_webhook_service.read_limited_request_body(
            request,
            max_bytes=print_webhook.INCOMING_WEBHOOK_REMOTE_IMAGE_MAX_BYTES,
        )
        job_payload = (image_bytes, content_type)
    else:
        raise HTTPException(
            status_code=415,
            detail="Expected Markdown, PNG, or JPEG print data",
        )

    if getattr(printer, "paper_out", False) is True:
        raise HTTPException(status_code=503, detail="Printer is out of paper")
    if not try_begin_print_job(debounce=False):
        raise HTTPException(status_code=423, detail="Printer is already busy")

    if isinstance(job_payload, str):
        print_task = asyncio.create_task(_run_cups_print_job(job_payload))
    else:
        image_bytes, image_content_type = job_payload
        print_task = asyncio.create_task(
            _run_cups_image_print_job(image_bytes, image_content_type)
        )
    _cups_print_wait_tasks.add(print_task)
    print_task.add_done_callback(_cups_print_wait_tasks.discard)
    try:
        result = await asyncio.wait_for(
            asyncio.shield(print_task),
            timeout=_CUPS_PRINT_WAIT_SECONDS,
        )
    except asyncio.TimeoutError:
        return JSONResponse(
            {
                "status": "printing",
                "detail": "Still printing; check /api/printer/status",
            },
            status_code=202,
        )

    status_codes = {
        "printed": 200,
        "cancelled": 409,
        "paper_out": 503,
        "invalid_image": 400,
        "error": 500,
    }
    return JSONResponse(
        result,
        status_code=status_codes.get(result.get("status"), 500),
    )


class AuthLoginRequest(BaseModel):
    password: str
    remember: bool = False


@app.get("/api/system/auth/status")
async def get_auth_status(request: Request):
    """Return privileged endpoint auth mode for UI guidance."""
    return get_admin_auth_status(request)


@app.post("/api/system/auth/login")
async def login_auth(request: Request, payload: AuthLoginRequest, response: Response):
    """Authenticate a settings session and set a signed cookie."""
    if not verify_admin_password(payload.password):
        raise HTTPException(
            status_code=401,
            detail="Invalid Device Password.",
            headers={"X-PC1-Auth-Required": "true"},
        )

    set_admin_session_cookie(
        response,
        remember=bool(payload.remember),
        secure=request.url.scheme == "https",
    )
    auth_status = get_admin_auth_status()
    auth_status["authenticated"] = True
    return {
        "message": "Authenticated",
        "auth": auth_status,
    }


@app.post("/api/system/auth/logout")
async def logout_auth(request: Request, response: Response):
    """Clear any saved settings session cookie."""
    clear_admin_session_cookie(response, secure=request.url.scheme == "https")
    return {"message": "Logged out"}


@app.get("/api/health")
async def health_check():
    """
    Health check endpoint for monitoring.
    Returns detailed status of all system components.
    """
    import os

    health = {"status": "healthy", "components": {}}

    # Check background tasks
    health["components"]["email_polling"] = (
        "running" if email_polling_task and not email_polling_task.done() else "stopped"
    )
    health["components"]["scheduler"] = (
        "running" if scheduler_task and not scheduler_task.done() else "stopped"
    )
    health["components"]["task_monitor"] = (
        "running" if task_monitor_task and not task_monitor_task.done() else "stopped"
    )

    # Per-module Slack connection status (only present when Slack modules exist)
    slack_statuses = slack_manager.get_statuses()
    if slack_statuses:
        health["components"]["slack"] = {
            module_id: status.get("status", "unknown")
            for module_id, status in slack_statuses.items()
        }

    # Check WiFi status
    try:
        wifi_status = wifi_manager.get_wifi_status()
        health["components"]["wifi"] = wifi_status.get("mode", "unknown")
        health["wifi_connected"] = wifi_status.get("connected", False)
    except Exception as e:
        health["components"]["wifi"] = f"error: {e}"

    # Check hardware drivers
    health["components"]["printer"] = (
        "available" if _printer_is_available() else "unavailable"
    )
    printer_transport = getattr(printer, "transport_name", None)
    if isinstance(printer_transport, str):
        health["components"]["printer_transport"] = (
            printer_transport if _printer_is_available() else "none"
        )
    if hardware.printer_uart_reboot_pending:
        health["reboot_pending"] = True
        health["components"]["printer_uart"] = "migration reboot pending"
    elif hardware.printer_uart_preparation is not None:
        health["components"]["printer_uart"] = (
            hardware.printer_uart_preparation.status
        )
    health["components"]["dial"] = "available" if dial else "unavailable"
    health["components"]["button"] = "available" if button else "unavailable"
    health["components"]["gpio"] = "available" if _is_raspberry_pi else "mock"

    # Check config file
    import app.config as config_module

    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(config_module.__file__)))
    config_path = os.path.join(base_dir, "config.json")
    health["components"]["config"] = (
        "exists" if os.path.exists(config_path) else "missing"
    )

    # Overall status
    critical_issues = []
    if health["components"]["email_polling"] == "stopped":
        critical_issues.append("email_polling stopped")
    if health["components"]["scheduler"] == "stopped":
        critical_issues.append("scheduler stopped")
    if _is_raspberry_pi and health["components"]["printer"] == "unavailable":
        critical_issues.append("printer unavailable")

    if critical_issues:
        health["status"] = "degraded"
        health["issues"] = critical_issues

    return health


@app.get("/status")
async def get_status():
    """Returns the current state of the device."""
    pos = dial.read_position()
    channel = settings.channels.get(pos)
    module_info = "unknown"
    if channel:
        if channel.modules:
            module_info = f"{len(channel.modules)} module(s)"
        elif channel.type:
            module_info = channel.type

    return {"state": "idle", "current_channel": pos, "current_module": module_info}


# --- SETTINGS API ---


@app.get(
    "/api/settings",
    response_model=Settings,
    dependencies=[Depends(require_admin_access)],
)
async def get_settings():
    return settings


def _normalize_imported_settings_data(data: dict) -> dict:
    normalized = dict(data or {})

    channels = normalized.get("channels", {})
    if isinstance(channels, dict):
        normalized_channels = {}
        for key, value in channels.items():
            try:
                normalized_channels[int(key)] = value
            except (ValueError, TypeError):
                normalized_channels[key] = value
        normalized["channels"] = normalized_channels

    if "time_sync_mode" not in normalized:
        normalized["time_sync_mode"] = "manual"

    return normalized


def _collect_settings_validation_warnings(new_settings: Settings) -> List[str]:
    validation_warnings: List[str] = []

    for module_id, module in new_settings.modules.items():
        if module_id == "unassigned":
            continue

        try:
            validate_module_config(module.type, module.config or {})
        except ValueError as exc:
            warning = f"{module_id} ({module.type}): {exc}"
            validation_warnings.append(warning)
            logging.warning("Validation warning: %s", warning)

    return validation_warnings


def _install_settings(new_settings: Settings) -> Settings:
    """Make ``new_settings`` the live settings everywhere.

    ``main.settings`` and ``app.config.settings`` must change together: the
    printer driver (darkness) and modules read ``app.config.settings``.
    """
    global settings
    import app.config as config_module

    settings = new_settings
    config_module.settings = new_settings
    return new_settings


def _schedule_cups_printer_reconciliation(
    background_tasks: BackgroundTasks,
    previous: CupsPrinterConfig,
    current: CupsPrinterConfig,
) -> None:
    if previous == current or (not previous.enabled and not current.enabled):
        return
    cups_printing.mark_reconciliation_pending(current)
    background_tasks.add_task(cups_printing.reconcile)


@app.post("/api/settings", dependencies=[Depends(require_admin_access)])
@settings_transaction
async def update_settings(new_settings: Settings, background_tasks: BackgroundTasks):
    """Replace the whole configuration and save it to disk.

    The settings page uses PATCH /api/settings instead, which changes only the fields
    it sends. This full replace is for API clients that send a complete config.
    """
    # A body without modules or channels would be filled in with factory defaults
    # and replace the user's modules: refuse it rather than guess.
    missing = {"modules", "channels"} - new_settings.model_fields_set
    if missing:
        raise HTTPException(
            status_code=422,
            detail=f"A full settings save must include {', '.join(sorted(missing))}. "
            "Use PATCH /api/settings to change single fields.",
        )

    # Modules are deleted one at a time (DELETE /api/modules/{id}) or all at once by a
    # reset, never by this endpoint. A save that drops all of them is a page that never
    # loaded the real settings and is sending its blank placeholders: refuse it.
    if settings.modules and not new_settings.modules:
        raise HTTPException(
            status_code=409,
            detail="Refusing to save settings with no modules. Reload the page and try again.",
        )

    return _apply_settings(new_settings, background_tasks)


# Fields PATCH /api/settings may change. Modules and channels have their own endpoints,
# so a page with an old copy of them can't write that copy back.
PATCHABLE_SETTINGS_FIELDS = frozenset(Settings.model_fields) - {"modules", "channels"}


@app.patch("/api/settings", dependencies=[Depends(require_admin_access)])
@settings_transaction
async def patch_settings(updates: Dict[str, Any], background_tasks: BackgroundTasks):
    """Change only the given global settings, leaving everything else as it is now.

    Keys that aren't settings (a search result's zipcode, say) are ignored, as a full
    save always did. Modules and channels are refused: they have their own endpoints.
    """
    blocked = {"modules", "channels"} & set(updates)
    if blocked:
        raise HTTPException(
            status_code=400,
            detail=f"These can't be changed here: {', '.join(sorted(blocked))}",
        )
    updates = {key: value for key, value in updates.items() if key in PATCHABLE_SETTINGS_FIELDS}
    try:
        new_settings = Settings(**{**settings.model_dump(), **updates})
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Invalid settings: {exc}") from exc
    return _apply_settings(new_settings, background_tasks)


@app.post("/api/channels/swap", dependencies=[Depends(require_admin_access)])
@settings_transaction
async def swap_channels(payload: Dict[str, int], background_tasks: BackgroundTasks):
    """Swap what two dial positions print, using the channels as they are now."""
    first, second = payload.get("first"), payload.get("second")
    if first not in range(1, 9) or second not in range(1, 9) or first == second:
        raise HTTPException(status_code=400, detail="Give two different channels from 1 to 8")
    channels = {position: channel.model_copy(deep=True) for position, channel in settings.channels.items()}
    empty = ChannelConfig(modules=[])
    channels[first], channels[second] = (
        settings.channels.get(second, empty).model_copy(deep=True),
        settings.channels.get(first, empty).model_copy(deep=True),
    )
    new_settings = settings.model_copy(deep=True)
    new_settings.channels = channels
    return _apply_settings(new_settings, background_tasks)


def _apply_settings(new_settings: Settings, background_tasks: BackgroundTasks) -> dict:
    """Make ``new_settings`` live, queue the save, and sync the system timezone."""
    previous_timezone = getattr(settings, "timezone", None)
    timezone_changed = new_settings.timezone != previous_timezone
    previous_cups_printer = settings.cups_printer.model_copy(deep=True)
    cups_printing.ensure_token(new_settings.cups_printer)

    # Update in-memory - create new settings object
    _install_settings(new_settings)

    validation_warnings = _collect_settings_validation_warnings(settings)

    # The settings transaction persists the change before returning.
    _schedule_cups_printer_reconciliation(
        background_tasks,
        previous_cups_printer,
        settings.cups_printer,
    )

    # Reconnect/disconnect Slack workspaces if Slack modules changed.
    background_tasks.add_task(slack_manager.reconcile)

    response = {"message": "Settings saved", "config": settings}
    if timezone_changed:
        timezone_sync = _sync_system_timezone(settings.timezone)
        response["timezone_sync"] = timezone_sync
        if timezone_sync.get("status") == "failed":
            logger.warning(
                "Paper Console timezone saved as %s, but system timezone sync failed: %s",
                settings.timezone,
                timezone_sync.get("error") or timezone_sync.get("message"),
            )
    if validation_warnings:
        response["validation_warnings"] = validation_warnings
    return response


@app.get("/api/settings/export", dependencies=[Depends(require_admin_access)])
async def export_settings():
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    payload = json.dumps(
        settings.model_dump(exclude_unset=False),
        indent=4,
    )
    return Response(
        content=payload,
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="pc1-config-{timestamp}.json"',
        },
    )


@app.post("/api/settings/import", dependencies=[Depends(require_admin_access)])
@settings_transaction
async def import_settings(
    request: Request,
    background_tasks: BackgroundTasks,
):
    """Import settings from a previously exported JSON config payload."""
    global settings
    import app.config as config_module

    try:
        raw_bytes = await request.body()
        raw_text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="Config file must be valid UTF-8 JSON") from exc

    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="Config file is not valid JSON") from exc

    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Config file must contain a JSON object")

    # An import replaces everything; a file without these would wipe them to defaults.
    missing = {"modules", "channels"} - set(data)
    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"Config file is missing {', '.join(sorted(missing))}. Use a file from Export.",
        )

    try:
        imported_settings = Settings(**_normalize_imported_settings_data(data))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid config file: {exc}") from exc

    previous_timezone = getattr(settings, "timezone", None)
    timezone_changed = imported_settings.timezone != previous_timezone
    previous_cups_printer = settings.cups_printer.model_copy(deep=True)
    cups_printing.ensure_token(imported_settings.cups_printer)

    _install_settings(imported_settings)
    validation_warnings = _collect_settings_validation_warnings(settings)
    _schedule_cups_printer_reconciliation(
        background_tasks,
        previous_cups_printer,
        settings.cups_printer,
    )
    background_tasks.add_task(slack_manager.reconcile)

    response = {
        "message": "Configuration imported",
        "config": settings,
    }
    if timezone_changed:
        timezone_sync = _sync_system_timezone(settings.timezone)
        response["timezone_sync"] = timezone_sync
        if timezone_sync.get("status") == "failed":
            logger.warning(
                "Paper Console timezone imported as %s, but system timezone sync failed: %s",
                settings.timezone,
                timezone_sync.get("error") or timezone_sync.get("message"),
            )
    if validation_warnings:
        response["validation_warnings"] = validation_warnings
    return response


@app.post("/api/settings/reset", dependencies=[Depends(require_admin_access)])
@settings_transaction
async def reset_settings(background_tasks: BackgroundTasks):
    """Resets all settings to their default values."""
    global settings

    # Create fresh settings instance (uses defaults from config.py)
    previous_cups_printer = settings.cups_printer.model_copy(deep=True)
    _install_settings(Settings())

    # The settings transaction persists the reset before returning.
    _schedule_cups_printer_reconciliation(
        background_tasks,
        previous_cups_printer,
        settings.cups_printer,
    )
    background_tasks.add_task(slack_manager.reconcile)

    return {"message": "Settings reset to defaults", "config": settings}


@app.post("/api/settings/reload", dependencies=[Depends(require_admin_access)])
async def reload_settings(background_tasks: BackgroundTasks):
    """Reloads settings from config.json on disk."""
    global settings
    import app.config as config_module

    async with config_lock:  # never read the file halfway through a save
        previous_settings = settings.model_copy(deep=True)
        new_settings = await asyncio.to_thread(load_config)
        previous_cups_printer = settings.cups_printer.model_copy(deep=True)
        cups_printing.ensure_token(new_settings.cups_printer)
        _install_settings(new_settings)
        if previous_cups_printer != settings.cups_printer:
            try:
                await asyncio.to_thread(save_config, settings.model_copy(deep=True))
            except Exception:
                _install_settings(previous_settings)
                raise

    asyncio.create_task(slack_manager.reconcile())
    _schedule_cups_printer_reconciliation(
        background_tasks,
        previous_cups_printer,
        settings.cups_printer,
    )

    return {"message": "Settings reloaded from disk", "config": settings}


# --- SYSTEM TIME API ---


def _read_system_timezone_info() -> Dict[str, Optional[str] | bool]:
    """Best-effort lookup of the host OS timezone."""
    try:
        if platform.system() == "Linux":
            try:
                result = subprocess.run(
                    ["timedatectl", "show", "-p", "Timezone", "--value"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                if result.returncode == 0 and result.stdout.strip():
                    return {
                        "timezone": result.stdout.strip(),
                        "found": True,
                    }
            except Exception:
                logger.debug("timedatectl timezone lookup failed", exc_info=True)

            try:
                with open("/etc/timezone", "r") as f:
                    timezone = f.read().strip()
                    if timezone:
                        return {
                            "timezone": timezone,
                            "found": True,
                        }
            except Exception:
                logger.debug("/etc/timezone fallback lookup failed", exc_info=True)

        timezone = os.environ.get("TZ")
        if timezone:
            return {
                "timezone": timezone,
                "found": True,
            }

        return {
            "timezone": None,
            "found": False,
            "message": "Could not detect system timezone",
        }
    except Exception as e:
        return {
            "timezone": None,
            "found": False,
            "error": str(e),
        }


def _sync_system_timezone(timezone: str) -> Dict[str, Optional[str] | bool]:
    """Best-effort OS timezone sync that never determines app behavior."""
    current_info = _read_system_timezone_info()
    current_timezone = current_info.get("timezone")
    if current_info.get("found") and current_timezone == timezone:
        return {
            "attempted": False,
            "success": True,
            "status": "already_synced",
            "timezone": timezone,
            "system_timezone": current_timezone,
            "message": f"System timezone already matches {timezone}.",
        }

    if platform.system() != "Linux":
        return {
            "attempted": False,
            "success": False,
            "status": "unsupported_platform",
            "timezone": timezone,
            "system_timezone": current_timezone,
            "message": "System timezone sync is only supported on Linux device builds.",
        }

    try:
        result = subprocess.run(
            ["sudo", "timedatectl", "set-timezone", timezone],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode != 0:
            return {
                "attempted": True,
                "success": False,
                "status": "failed",
                "timezone": timezone,
                "system_timezone": current_timezone,
                "error": (result.stderr or "Failed to set timezone").strip(),
                "message": (
                    f"Paper Console will use {timezone}, but system timezone sync failed."
                ),
            }
    except subprocess.TimeoutExpired:
        return {
            "attempted": True,
            "success": False,
            "status": "failed",
            "timezone": timezone,
            "system_timezone": current_timezone,
            "error": "Command timed out",
            "message": (
                f"Paper Console will use {timezone}, but system timezone sync timed out."
            ),
        }
    except Exception as e:
        return {
            "attempted": True,
            "success": False,
            "status": "failed",
            "timezone": timezone,
            "system_timezone": current_timezone,
            "error": str(e),
            "message": (
                f"Paper Console will use {timezone}, but system timezone sync failed."
            ),
        }

    refreshed_info = _read_system_timezone_info()
    return {
        "attempted": True,
        "success": True,
        "status": "synced",
        "timezone": timezone,
        "system_timezone": refreshed_info.get("timezone") or timezone,
        "message": f"System timezone synced to {timezone}.",
    }


@app.get("/api/system/timezone")
async def get_system_timezone():
    """
    Get the current system timezone.
    """
    return _read_system_timezone_info()


@app.get("/api/system/timezone/list")
async def list_timezones():
    """
    Get a list of available timezones.
    Returns common US timezones and a few others.
    """
    # Common timezones organized by region
    timezones = {
        "US Eastern": [
            "America/New_York",
            "America/Detroit",
            "America/Indiana/Indianapolis",
            "America/Indiana/Vevay",
            "America/Indiana/Vincennes",
            "America/Indiana/Winamac",
            "America/Kentucky/Louisville",
            "America/Kentucky/Monticello",
        ],
        "US Central": [
            "America/Chicago",
            "America/Indiana/Knox",
            "America/Indiana/Tell_City",
            "America/Menominee",
            "America/North_Dakota/Center",
            "America/North_Dakota/New_Salem",
            "America/North_Dakota/Beulah",
        ],
        "US Mountain": [
            "America/Denver",
            "America/Boise",
        ],
        "US Arizona": [
            "America/Phoenix",
        ],
        "US Pacific": [
            "America/Los_Angeles",
            "America/Anchorage",
            "America/Juneau",
            "America/Sitka",
            "America/Metlakatla",
            "America/Yakutat",
            "America/Nome",
        ],
        "US Territories": [
            "Pacific/Honolulu",
            "America/Puerto_Rico",
            "America/St_Thomas",
            "Pacific/Guam",
            "Pacific/Saipan",
            "Pacific/Pago_Pago",
        ],
        "Other": [
            "UTC",
            "Europe/London",
            "Europe/Paris",
            "Asia/Tokyo",
            "Australia/Sydney",
        ],
    }

    # Flatten into a simple list with labels
    timezone_list = []
    for region, tz_list in timezones.items():
        for tz in tz_list:
            timezone_list.append({"value": tz, "label": tz, "region": region})

    return {"timezones": timezone_list}


class SetTimezoneRequest(BaseModel):
    timezone: str


@app.post("/api/system/timezone", dependencies=[Depends(require_admin_access)])
async def set_system_timezone(request: SetTimezoneRequest):
    """
    Set the system timezone.
    Requires root/admin privileges on Linux.
    """
    timezone = request.timezone
    try:
        # Validate timezone format
        try:
            pytz.timezone(timezone)
        except Exception:
            return {
                "success": False,
                "error": f"Invalid timezone: {timezone}",
                "message": "The specified timezone is not valid.",
            }

        result = _sync_system_timezone(timezone)
        return {
            "success": bool(result.get("success")),
            **result,
        }
    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "message": "An error occurred while setting timezone.",
        }


@app.get("/api/system/time")
async def get_system_time():
    """
    Get the current system time and date.
    Returns time in the configured timezone and format.
    """
    try:
        from app.config import format_time

        tz = pytz.timezone(settings.timezone)
        now = datetime.now(tz)

        # Format time according to user's preference
        time_formatted = format_time(now, settings.time_format)
        date_str = now.strftime("%Y-%m-%d")

        # Format full datetime string with date and formatted time
        formatted = f"{date_str} {time_formatted}"

        return {
            "datetime": now.isoformat(),
            "date": date_str,
            "time": now.strftime("%H:%M:%S"),
            "timezone": settings.timezone,
            "formatted": formatted,
            "time_formatted": time_formatted,
        }
    except Exception as e:
        # Fallback to UTC if timezone is invalid
        from app.config import format_time

        now = datetime.now(pytz.UTC)
        time_formatted = format_time(now, settings.time_format)
        date_str = now.strftime("%Y-%m-%d")
        formatted = f"{date_str} {time_formatted}"

        return {
            "datetime": now.isoformat(),
            "date": date_str,
            "time": now.strftime("%H:%M:%S"),
            "timezone": "UTC",
            "formatted": formatted,
            "time_formatted": time_formatted,
            "error": str(e),
        }


class SetTimeRequest(BaseModel):
    date: str
    time: str


@app.post("/api/system/time", dependencies=[Depends(require_admin_access)])
async def set_system_time(request: SetTimeRequest):
    """
    Set the system time and date.

    Args:
        date: Date in YYYY-MM-DD format
        time: Time in HH:MM:SS format
    """
    date = request.date
    time = request.time
    try:
        # Validate date and time format
        datetime.strptime(date, "%Y-%m-%d")
        datetime.strptime(time, "%H:%M:%S")

        # Combine date and time
        datetime_str = f"{date} {time}"

        if platform.system() == "Linux":
            # Disable NTP sync first to prevent it from overriding manual time setting
            # This is critical - NTP will immediately override manual time if enabled
            try:
                ntp_result = subprocess.run(
                    ["sudo", "timedatectl", "set-ntp", "false"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                if ntp_result.returncode != 0:
                    print(f"Warning: Failed to disable NTP: {ntp_result.stderr}")
            except Exception as e:
                print(f"Warning: Error disabling NTP: {e}")

            # On Linux/Raspberry Pi, use 'date' command with sudo
            # Format: sudo date -s "YYYY-MM-DD HH:MM:SS"
            # This sets the time in the system's local timezone
            print(f"Setting system time to: {datetime_str}")
            result = subprocess.run(
                ["sudo", "date", "-s", datetime_str],
                capture_output=True,
                text=True,
                timeout=5,
            )

            print(
                f"Date command result: returncode={result.returncode}, stdout={result.stdout}, stderr={result.stderr}"
            )

            if result.returncode != 0:
                return {
                    "success": False,
                    "error": result.stderr
                    or "Failed to set system time. May require root privileges.",
                    "message": "Could not set system time. Ensure the application has sudo privileges or run as root.",
                }

            # Also sync hardware clock if available
            try:
                subprocess.run(["sudo", "hwclock", "--systohc"], timeout=5, check=False)
            except Exception:
                logger.debug("Ignoring hwclock sync failure after manual time set", exc_info=True)

            return {
                "success": True,
                "message": f"System time set to {datetime_str}. NTP sync disabled to preserve manual setting.",
                "datetime": datetime_str,
            }
        elif platform.system() == "Windows":
            # On Windows, use 'date' and 'time' commands
            # Note: This may require admin privileges
            date_cmd = f'date {date.replace("-", "/")}'
            time_cmd = f"time {time}"

            result1 = subprocess.run(
                date_cmd, shell=True, capture_output=True, text=True, timeout=5
            )
            result2 = subprocess.run(
                time_cmd, shell=True, capture_output=True, text=True, timeout=5
            )

            if result1.returncode != 0 or result2.returncode != 0:
                return {
                    "success": False,
                    "error": "Failed to set system time on Windows. May require admin privileges.",
                    "message": "Could not set system time. Run as administrator.",
                }

            return {
                "success": True,
                "message": f"System time set to {datetime_str}",
                "datetime": datetime_str,
            }
        else:
            return {
                "success": False,
                "error": f"Setting system time not supported on {platform.system()}",
                "message": "System time setting is only supported on Linux and Windows.",
            }

    except ValueError as e:
        return {
            "success": False,
            "error": f"Invalid date or time format: {str(e)}",
            "message": "Date must be YYYY-MM-DD and time must be HH:MM:SS",
        }
    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "error": "Command timed out",
            "message": "Setting system time timed out. Please try again.",
        }
    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "message": "An error occurred while setting system time.",
        }


@app.post("/api/system/time/sync/disable", dependencies=[Depends(require_admin_access)])
async def disable_ntp_sync():
    """
    Disable NTP synchronization to allow manual time setting.
    """
    try:
        if platform.system() == "Linux":
            result = subprocess.run(
                ["sudo", "timedatectl", "set-ntp", "false"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode == 0:
                return {
                    "success": True,
                    "message": "NTP synchronization disabled. Manual time setting is now active.",
                }
            else:
                return {
                    "success": False,
                    "error": result.stderr or "Failed to disable NTP",
                    "message": "Could not disable NTP sync. Manual time may be overridden.",
                }
        return {"success": True, "message": "NTP sync disabled"}
    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "message": "Error disabling NTP sync",
        }


@app.post("/api/system/time/sync", dependencies=[Depends(require_admin_access)])
async def sync_system_time():
    """
    Automatically synchronize system time using NTP.
    Requires internet connection.
    """
    try:
        if platform.system() == "Linux":
            # Use timedatectl to sync with NTP
            result = subprocess.run(
                ["sudo", "timedatectl", "set-ntp", "true"],
                capture_output=True,
                text=True,
                timeout=10,
            )

            if result.returncode != 0:
                # Try alternative: ntpdate (if available)
                try:
                    result2 = subprocess.run(
                        ["sudo", "ntpdate", "-s", "pool.ntp.org"],
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    if result2.returncode == 0:
                        # Sync hardware clock
                        subprocess.run(
                            ["sudo", "hwclock", "--systohc"], timeout=5, check=False
                        )
                        return {
                            "success": True,
                            "message": "Time synchronized with NTP servers",
                        }
                except Exception:
                    logger.debug("ntpdate fallback failed", exc_info=True)

                return {
                    "success": False,
                    "error": result.stderr or "Failed to sync time with NTP",
                    "message": "Could not synchronize time. Ensure NTP is configured or try manual time setting.",
                }

            # Sync hardware clock
            try:
                subprocess.run(["sudo", "hwclock", "--systohc"], timeout=5, check=False)
            except Exception:
                logger.debug("Ignoring hwclock sync failure after NTP enable", exc_info=True)

            return {
                "success": True,
                "message": "Time synchronization enabled. System will sync with NTP servers.",
            }

        elif platform.system() == "Windows":
            # On Windows, use w32tm to sync
            result = subprocess.run(
                ["w32tm", "/resync"],
                shell=True,
                capture_output=True,
                text=True,
                timeout=10,
            )

            if result.returncode != 0:
                return {
                    "success": False,
                    "error": result.stderr or "Failed to sync time",
                    "message": "Could not synchronize time. May require admin privileges.",
                }

            return {
                "success": True,
                "message": "Time synchronized with Windows Time service",
            }

        else:
            return {
                "success": False,
                "error": f"Time sync not supported on {platform.system()}",
                "message": "Automatic time synchronization is only supported on Linux and Windows.",
            }

    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "error": "Command timed out",
            "message": "Time synchronization timed out. Please try again.",
        }
    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "message": "An error occurred while synchronizing time.",
        }


# --- SSH MANAGEMENT API ---


@app.get("/api/system/version")
async def get_current_version():
    """
    Get the current version identifier without checking for updates.
    """
    try:
        project_root = _get_project_root()
        install_mode = _get_install_mode(project_root)

        if install_mode == "production":
            version_file = project_root / ".version"
            if version_file.exists():
                version_text = version_file.read_text(encoding="utf-8").strip()
                if version_text:
                    return {
                        "version": version_text,
                        "install_mode": install_mode,
                        "can_convert_to_production": False,
                    }
            return {
                "version": "unknown",
                "install_mode": install_mode,
                "can_convert_to_production": False,
            }

        # Development clones report the current git commit.
        # If a stale .version exists alongside .git, the install still behaves as dev.
        current_commit_result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=project_root,
            capture_output=True,
            text=True,
            timeout=5,
        )

        current_commit = (
            current_commit_result.stdout.strip()
            if current_commit_result.returncode == 0
            else "unknown"
        )

        return {
            "version": current_commit,
            "install_mode": install_mode,
            "can_convert_to_production": True,
        }

    except Exception as e:
        return {
            "version": "unknown",
            "install_mode": "unknown",
            "can_convert_to_production": False,
            "error": str(e),
        }


def _get_project_root() -> Path:
    """Return the project root directory (parent of app/)."""
    return Path(__file__).parent.parent


def _get_install_mode(project_root: Optional[Path] = None) -> str:
    root = project_root or _get_project_root()
    return "development" if (root / ".git").exists() else "production"


def _get_release_channel() -> str:
    channel = str(getattr(settings, "release_channel", "stable") or "stable").strip().lower()
    return "beta" if channel == "beta" else "stable"


def _should_include_prereleases() -> bool:
    return _get_release_channel() == "beta"


def _parse_semver_tag(tag_name: object) -> Optional[tuple[int, int, int, tuple[str, ...]]]:
    tag = str(tag_name or "").strip()
    match = SEMVER_TAG_RE.match(tag)
    if not match:
        return None

    prerelease = match.group("prerelease")
    return (
        int(match.group("major")),
        int(match.group("minor")),
        int(match.group("patch")),
        tuple(prerelease.split(".")) if prerelease else (),
    )


def _compare_prerelease_identifiers(left: str, right: str) -> int:
    left_is_numeric = left.isdigit()
    right_is_numeric = right.isdigit()

    if left_is_numeric and right_is_numeric:
        left_num = int(left)
        right_num = int(right)
        return (left_num > right_num) - (left_num < right_num)

    if left_is_numeric != right_is_numeric:
        return -1 if left_is_numeric else 1

    return (left > right) - (left < right)


def _compare_semver_tags(
    left: tuple[int, int, int, tuple[str, ...]],
    right: tuple[int, int, int, tuple[str, ...]],
) -> int:
    left_core = left[:3]
    right_core = right[:3]
    if left_core != right_core:
        return (left_core > right_core) - (left_core < right_core)

    left_prerelease = left[3]
    right_prerelease = right[3]
    if not left_prerelease and not right_prerelease:
        return 0
    if not left_prerelease:
        return 1
    if not right_prerelease:
        return -1

    for left_part, right_part in zip(left_prerelease, right_prerelease):
        comparison = _compare_prerelease_identifiers(left_part, right_part)
        if comparison:
            return comparison

    return (len(left_prerelease) > len(right_prerelease)) - (
        len(left_prerelease) < len(right_prerelease)
    )


def _is_release_newer_than_current(latest_version: str, current_version: str) -> bool:
    latest_semver = _parse_semver_tag(latest_version)
    current_semver = _parse_semver_tag(current_version)
    if latest_semver and current_semver:
        return _compare_semver_tags(latest_semver, current_semver) > 0
    return latest_version != current_version


def _is_prerelease_tag(tag_name: str) -> bool:
    semver = _parse_semver_tag(tag_name)
    return bool(semver and semver[3])


def _is_release_target_available(
    target_version: str,
    current_version: str,
    *,
    release_channel: str,
) -> bool:
    if not target_version or target_version == current_version:
        return False

    if _is_release_newer_than_current(target_version, current_version):
        return True

    return (
        release_channel == "stable"
        and _is_prerelease_tag(current_version)
        and not _is_prerelease_tag(target_version)
    )


def _select_release_from_list(
    releases: object,
    *,
    include_prerelease: bool,
) -> Dict[str, object]:
    if not isinstance(releases, list):
        raise RuntimeError("Release server returned an unexpected response.")

    target_lane = "stable or beta" if include_prerelease else "stable"
    best_release: Optional[Dict[str, object]] = None
    best_version: Optional[tuple[int, int, int, tuple[str, ...]]] = None

    for release_data in releases:
        if not isinstance(release_data, dict):
            continue
        if release_data.get("draft"):
            continue

        is_prerelease = bool(release_data.get("prerelease"))
        if is_prerelease and not include_prerelease:
            continue

        version = _parse_semver_tag(release_data.get("tag_name"))
        if not version:
            continue

        if best_version is None or _compare_semver_tags(version, best_version) > 0:
            best_release = release_data
            best_version = version

    if best_release is not None:
        return best_release

    raise RuntimeError(f"No published {target_lane} releases are available.")


def _fetch_release_data(
    release_repo: str,
    *,
    release_tag: str = "",
    include_prerelease: bool = False,
) -> Dict[str, object]:
    import requests

    if release_tag:
        release_path = f"releases/tags/{release_tag}"
        release_resp = requests.get(
            f"https://api.github.com/repos/{release_repo}/{release_path}",
            headers={"User-Agent": "PC-1-OTA-Updater"},
            timeout=10,
        )
        release_resp.raise_for_status()
        return release_resp.json()

    release_resp = requests.get(
        f"https://api.github.com/repos/{release_repo}/releases",
        headers={"User-Agent": "PC-1-OTA-Updater"},
        timeout=10,
    )
    release_resp.raise_for_status()
    return _select_release_from_list(
        release_resp.json(),
        include_prerelease=include_prerelease,
    )


MAX_RELEASE_NOTES_CHARS = 12000


def _release_notes_payload(release_data: Dict[str, object]) -> Dict[str, object]:
    """Extract user-facing release note metadata from GitHub release data."""
    notes = str(release_data.get("body") or "").strip()
    notes_truncated = False
    if len(notes) > MAX_RELEASE_NOTES_CHARS:
        notes = notes[: MAX_RELEASE_NOTES_CHARS - 3].rstrip() + "..."
        notes_truncated = True

    return {
        "release_name": str(release_data.get("name") or "").strip(),
        "release_notes": notes,
        "release_notes_truncated": notes_truncated,
        "release_url": str(release_data.get("html_url") or "").strip(),
        "published_at": str(release_data.get("published_at") or "").strip(),
        "is_prerelease": bool(release_data.get("prerelease")),
    }


def _get_release_bundle_metadata(
    release_repo: str,
    *,
    release_tag: str = "",
    include_prerelease: bool = False,
) -> Dict[str, str]:
    release_data = _fetch_release_data(
        release_repo,
        release_tag=release_tag,
        include_prerelease=include_prerelease,
    )

    tag_name = (release_data.get("tag_name") or "").strip()
    if not tag_name:
        raise RuntimeError("Release metadata did not include tag_name")

    assets = release_data.get("assets") or []
    preferred_asset_name = f"pc1-{tag_name}.tar.gz"
    checksum_asset_name = f"pc1-{tag_name}.sha256"

    tar_asset = next(
        (asset for asset in assets if asset.get("name") == preferred_asset_name),
        None,
    )
    if not tar_asset:
        raise RuntimeError(
            "Latest release is missing the required production bundle asset "
            f"'{preferred_asset_name}'."
        )

    checksum_asset = next(
        (asset for asset in assets if asset.get("name") == checksum_asset_name),
        None,
    )
    aggregate_checksum_asset = next(
        (
            asset
            for asset in assets
            if str(asset.get("name", "")).lower() in {"sha256sums", "sha256sums.txt"}
        ),
        None,
    )

    tarball_url = (tar_asset.get("browser_download_url") or "").strip()
    tarball_name = str(tar_asset.get("name") or "").strip()
    if not tarball_url:
        raise RuntimeError("Release bundle metadata did not include a download URL")

    checksum_url = (
        (checksum_asset.get("browser_download_url") or "").strip()
        if checksum_asset
        else ""
    )
    aggregate_checksum_url = (
        (aggregate_checksum_asset.get("browser_download_url") or "").strip()
        if aggregate_checksum_asset
        else ""
    )

    return {
        "tag_name": tag_name,
        "tarball_name": tarball_name,
        "tarball_url": tarball_url,
        "checksum_url": checksum_url,
        "aggregate_checksum_url": aggregate_checksum_url,
    }


def _extract_expected_sha_from_checksum_text(
    checksum_text: str, tarball_name: str
) -> str:
    for raw_line in checksum_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) == 1 and len(parts[0]) >= 64:
            return parts[0].strip().lower()
        if len(parts) >= 2 and parts[-1].lstrip("*") == tarball_name:
            return parts[0].strip().lower()
    return ""


def _install_release_bundle(
    project_root: Path,
    release_repo: str,
    *,
    expected_sha: str = "",
    release_tag: str = "",
    include_prerelease: bool = False,
) -> str:
    import hashlib
    import requests
    import tarfile
    import tempfile

    release_meta = _get_release_bundle_metadata(
        release_repo,
        release_tag=release_tag,
        include_prerelease=include_prerelease,
    )
    tag_name = release_meta["tag_name"]
    tarball_name = release_meta["tarball_name"]
    tarball_url = release_meta["tarball_url"]

    with tempfile.TemporaryDirectory(prefix="pc1-update-") as tmp_dir:
        tar_path = Path(tmp_dir) / tarball_name
        sha256 = hashlib.sha256()

        with requests.get(
            tarball_url,
            headers={"User-Agent": "PC-1-OTA-Updater"},
            timeout=20,
            stream=True,
        ) as download_resp:
            download_resp.raise_for_status()
            with open(tar_path, "wb") as tar_file:
                for chunk in download_resp.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    tar_file.write(chunk)
                    sha256.update(chunk)

        resolved_expected_sha = (expected_sha or "").strip().lower()
        if not resolved_expected_sha:
            checksum_candidates = [
                release_meta["checksum_url"],
                release_meta["aggregate_checksum_url"],
            ]
            for checksum_url in checksum_candidates:
                if not checksum_url:
                    continue
                checksum_resp = requests.get(
                    checksum_url,
                    headers={"User-Agent": "PC-1-OTA-Updater"},
                    timeout=10,
                )
                if not checksum_resp.ok:
                    continue
                resolved_expected_sha = _extract_expected_sha_from_checksum_text(
                    checksum_resp.text,
                    tarball_name,
                )
                if resolved_expected_sha:
                    break

        actual_sha = sha256.hexdigest().lower()
        if resolved_expected_sha and actual_sha != resolved_expected_sha:
            raise RuntimeError("SHA256 mismatch for downloaded update package")

        extract_dir = Path(tmp_dir) / "extract"
        extract_dir.mkdir(parents=True, exist_ok=True)

        with tarfile.open(tar_path, "r:gz") as tar:
            def _is_within_directory(directory: Path, target: Path) -> bool:
                abs_directory = directory.resolve()
                abs_target = target.resolve()
                return str(abs_target).startswith(str(abs_directory))

            for member in tar.getmembers():
                member_path = extract_dir / member.name
                if not _is_within_directory(extract_dir, member_path):
                    raise ValueError("Update package contains invalid file paths")
            tar.extractall(extract_dir)

        extracted_items = [p for p in extract_dir.iterdir()]
        source_dir = (
            extracted_items[0]
            if len(extracted_items) == 1 and extracted_items[0].is_dir()
            else extract_dir
        )
        _validate_production_update_bundle(source_dir)

        version_file = project_root / ".version"

        # Older builds kept Adventure saves inside app/, which is about to be replaced.
        # If they can't be moved out, stop here rather than lose them.
        from app.modules.adventure import migrate_legacy_saves

        if not migrate_legacy_saves():
            raise RuntimeError("Could not move Adventure saves out of app/; update stopped")

        # The user's own files are never in a release bundle; skipping them by name means
        # an update can't touch them even if one slips in. They stay in place rather than
        # being copied out and back, which could undo a settings save made meanwhile.
        excluded = {".git", ".github", "__pycache__", ".venv", *USER_STATE_NAMES}
        for item in source_dir.iterdir():
            if item.name in excluded:
                continue
            dest = project_root / item.name
            if dest.exists():
                if dest.is_dir() and not dest.is_symlink():
                    shutil.rmtree(dest)
                else:
                    dest.unlink()
            if item.is_dir():
                shutil.copytree(item, dest)
            else:
                shutil.copy2(item, dest)

        version_file.write_text(tag_name, encoding="utf-8")

    return tag_name


# Files and folders at the project root that belong to the user, not to a release.
USER_STATE_NAMES = frozenset(
    {
        "config.json",
        "config.json.bak",
        "config.json.tmp",
        "config.json.corrupt",
        "config.json.restore",
        ".env",
        "last_good",
        "adventure_saves",
        ".welcome_printed",
        "printer-incidents.log",
    }
)


def _restart_pc1_service() -> None:
    if platform.system() != "Linux":
        return

    subprocess.run(
        ["sudo", "systemctl", "reset-failed", "pc-1.service"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    restart_result = subprocess.run(
        ["sudo", "systemctl", "restart", "pc-1.service"],
        capture_output=True,
        text=True,
        timeout=15,
    )

    # systemctl restart returns 0 on success, but even if it returns non-zero,
    # the service might still restart. Check the actual service status instead.
    if restart_result.returncode != 0:
        time.sleep(3)
        status_result = subprocess.run(
            ["systemctl", "is-active", "pc-1.service"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if (
            status_result.returncode == 0
            and status_result.stdout.strip() == "active"
        ):
            pass

    time.sleep(1)


@app.get("/api/system/updates/check")
async def check_for_updates():
    """
    Check if there are updates available from the remote repository.
    Returns user-friendly status information.
    """
    try:
        import subprocess
        from pathlib import Path

        # Get the project root directory (parent of app/)
        project_root = Path(__file__).parent.parent

        # Development mode: use git-based compare
        if (project_root / ".git").exists():
            # Get current branch
            branch_result = subprocess.run(
                ["git", "rev-parse", "--abbrev-ref", "HEAD"],
                cwd=project_root,
                capture_output=True,
                text=True,
                timeout=5,
            )

            if branch_result.returncode != 0:
                return {
                    "available": False,
                    "message": "Could not determine current branch",
                    "error": branch_result.stderr,
                }

            current_branch = branch_result.stdout.strip()

            # Get current commit hash (short)
            current_commit_result = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=project_root,
                capture_output=True,
                text=True,
                timeout=5,
            )

            current_commit = (
                current_commit_result.stdout.strip()
                if current_commit_result.returncode == 0
                else "unknown"
            )

            # Fetch from origin (without pulling)
            fetch_result = subprocess.run(
                ["git", "fetch", "origin", current_branch],
                cwd=project_root,
                capture_output=True,
                text=True,
                timeout=30,
            )

            if fetch_result.returncode != 0:
                return {
                    "available": False,
                    "message": "Could not check for updates",
                    "error": "Unable to connect to the update server. Check your internet connection.",
                    "current_commit": current_commit,
                }

            # Compare local vs remote
            local_commit_result = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=project_root,
                capture_output=True,
                text=True,
                timeout=5,
            )
            remote_commit_result = subprocess.run(
                ["git", "rev-parse", f"origin/{current_branch}"],
                cwd=project_root,
                capture_output=True,
                text=True,
                timeout=5,
            )

            if local_commit_result.returncode != 0 or remote_commit_result.returncode != 0:
                return {
                    "available": False,
                    "message": "Could not compare versions",
                    "error": "Unable to determine version information.",
                }

            local_commit = local_commit_result.stdout.strip()
            remote_commit = remote_commit_result.stdout.strip()

            # Check if there are updates
            if local_commit == remote_commit:
                return {
                    "available": False,
                    "up_to_date": True,
                    "message": "You're on the latest version",
                    "current_version": current_commit,
                }

            # Count commits behind
            behind_result = subprocess.run(
                [
                    "git",
                    "rev-list",
                    "--count",
                    f"{local_commit}..origin/{current_branch}",
                ],
                cwd=project_root,
                capture_output=True,
                text=True,
                timeout=5,
            )
            commits_behind = (
                int(behind_result.stdout.strip())
                if behind_result.returncode == 0
                else 0
            )

            latest_version_result = subprocess.run(
                ["git", "rev-parse", "--short", f"origin/{current_branch}"],
                cwd=project_root,
                capture_output=True,
                text=True,
                timeout=5,
            )
            latest_version = (
                latest_version_result.stdout.strip()
                if latest_version_result.returncode == 0
                else "unknown"
            )

            return {
                "available": True,
                "up_to_date": False,
                "message": (
                    "New update available!"
                    if commits_behind > 0
                    else "Update available"
                ),
                "commits_behind": commits_behind,
                "current_version": current_commit,
                "latest_version": latest_version,
            }

        # Production mode: use GitHub releases and .version marker
        release_repo = os.environ.get("PC1_UPDATE_GITHUB_REPO", "travmiller/paper-console")
        release_channel = _get_release_channel()
        current_version = "unknown"
        version_file = project_root / ".version"
        if version_file.exists():
            version_text = version_file.read_text(encoding="utf-8").strip()
            if version_text:
                current_version = version_text

        try:
            release_data = _fetch_release_data(
                release_repo,
                include_prerelease=_should_include_prereleases(),
            )
        except RuntimeError as e:
            return {
                "available": False,
                "message": "Could not check for updates",
                "error": str(e),
                "current_version": current_version,
                "release_channel": release_channel,
            }
        except Exception:
            return {
                "available": False,
                "message": "Could not check for updates",
                "error": "Unable to reach the release server.",
                "current_version": current_version,
                "release_channel": release_channel,
            }

        latest_version = (release_data.get("tag_name") or "").strip() or "unknown"
        release_notes = _release_notes_payload(release_data)
        if latest_version == "unknown":
            return {
                "available": False,
                "message": "Could not compare versions",
                "error": "Unable to determine version information.",
                "current_version": current_version,
                "release_channel": release_channel,
            }

        if not _is_release_target_available(
            latest_version,
            current_version,
            release_channel=release_channel,
        ):
            return {
                "available": False,
                "up_to_date": True,
                "message": "You're on the latest version",
                "current_version": current_version,
                "latest_version": latest_version,
                "release_channel": release_channel,
                **release_notes,
            }

        return {
            "available": True,
            "up_to_date": False,
            "message": "New update available!",
            "commits_behind": 1,
            "current_version": current_version,
            "latest_version": latest_version,
            "release_channel": release_channel,
            **release_notes,
        }

    except subprocess.TimeoutExpired:
        return {
            "available": False,
            "message": "Update check timed out",
            "error": "The update check took too long. Please try again.",
        }
    except Exception as e:
        return {
            "available": False,
            "message": "Could not check for updates",
            "error": f"Something went wrong: {str(e)}",
        }


def _update_requirements_path(project_root: Path, is_dev: bool) -> Path:
    pi_requirements = project_root / "requirements-pi.txt"
    if not is_dev and pi_requirements.exists():
        return pi_requirements
    return project_root / "requirements.txt"


def _ensure_update_virtualenv(project_root: Path) -> Path:
    venv_dir = project_root / ".venv"
    venv_python = venv_dir / "bin" / "python"
    if venv_python.exists():
        return venv_python

    bootstrap_python = shutil.which("python3") or sys.executable
    logger.warning(
        "Update install missing repo virtualenv; recreating %s using %s",
        venv_dir,
        bootstrap_python,
    )

    create_result = subprocess.run(
        [bootstrap_python, "-m", "venv", str(venv_dir)],
        cwd=project_root,
        capture_output=True,
        text=True,
        timeout=120,
    )
    if create_result.returncode != 0 or not venv_python.exists():
        detail = (create_result.stderr or create_result.stdout or "").strip()[:500]
        raise RuntimeError(
            "Could not create application virtual environment"
            + (f": {detail}" if detail else "")
        )

    return venv_python


def _install_update_dependencies(
    project_root: Path, is_dev: bool
) -> subprocess.CompletedProcess:
    requirements_path = _update_requirements_path(project_root, is_dev)
    if not requirements_path.exists():
        raise RuntimeError(f"Missing dependency file: {requirements_path.name}")

    python_exec = _ensure_update_virtualenv(project_root)
    return subprocess.run(
        [str(python_exec), "-m", "pip", "install", "-r", str(requirements_path)],
        cwd=project_root,
        capture_output=True,
        text=True,
        timeout=300,  # 5 minutes specifically for slow installs on Pi
    )


def _disable_wifi_power_save_for_saved_connections() -> bool:
    """Best-effort OTA migration for deployed units with existing WiFi profiles."""
    try:
        list_result = subprocess.run(
            ["nmcli", "-t", "-f", "UUID,TYPE", "connection", "show"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if list_result.returncode != 0:
            logger.warning(
                "Could not list NetworkManager connections for power-save migration: %s",
                (list_result.stderr or list_result.stdout or "").strip()[:300],
            )
            return False

        wifi_connection_uuids = []
        for line in list_result.stdout.splitlines():
            parts = line.split(":")
            if len(parts) >= 2:
                connection_uuid, conn_type = parts[0].strip(), parts[1].strip()
                if connection_uuid and conn_type == "802-11-wireless":
                    wifi_connection_uuids.append(connection_uuid)

        modified_any = False
        for connection_uuid in wifi_connection_uuids:
            modify_result = subprocess.run(
                [
                    "sudo",
                    "nmcli",
                    "connection",
                    "modify",
                    "uuid",
                    connection_uuid,
                    "802-11-wireless.powersave",
                    "2",
                ],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if modify_result.returncode == 0:
                modified_any = True
                continue

            logger.warning(
                "Could not disable WiFi power saving for connection %s: %s",
                connection_uuid,
                (modify_result.stderr or modify_result.stdout or "").strip()[:300],
            )

        if modified_any:
            subprocess.run(
                ["sudo", "nmcli", "connection", "reload"],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            subprocess.run(
                ["sudo", "nmcli", "device", "reapply", "wlan0"],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )

        return modified_any
    except Exception:
        logger.warning(
            "WiFi power-save OTA migration failed unexpectedly", exc_info=True
        )
        return False


def _repair_wifi_power_save_persistence() -> bool:
    """Best-effort runtime repair for persistent WiFi powersave disablement."""
    if platform.system() != "Linux":
        return False

    helper_ok = wifi_manager.ensure_wifi_powersave_disabled()
    profile_ok = _disable_wifi_power_save_for_saved_connections()
    return helper_ok or profile_ok


def _validate_production_update_bundle(source_dir: Path) -> None:
    required_paths = [
        source_dir / "web" / "dist" / "index.html",
        source_dir / "run.sh",
        source_dir / "app",
    ]
    missing = [path for path in required_paths if not path.exists()]
    if missing:
        missing_list = ", ".join(str(path.relative_to(source_dir)) for path in missing)
        raise RuntimeError(
            "Production update bundle is missing required runtime assets: "
            f"{missing_list}"
        )


@app.post("/api/system/updates/install", dependencies=[Depends(require_admin_access)])
async def install_updates():
    """
    Install available updates and restart the service.
    """
    try:
        project_root = _get_project_root()

        # Check if we're running from a git clone (dev mode)
        is_dev = (project_root / ".git").exists()

        # If in dev mode, keep the old git pull logic for convenience
        if is_dev:
            # Get current branch
            branch_result = subprocess.run(
                ["git", "rev-parse", "--abbrev-ref", "HEAD"],
                cwd=project_root,
                capture_output=True,
                text=True,
                timeout=5,
            )

            if branch_result.returncode != 0:
                return {
                    "success": False,
                    "message": "Could not determine current branch",
                    "error": branch_result.stderr,
                }

            current_branch = branch_result.stdout.strip()

            # Pull latest changes
            pull_result = subprocess.run(
                ["git", "pull", "origin", current_branch],
                cwd=project_root,
                capture_output=True,
                text=True,
                timeout=60,
            )

            if pull_result.returncode != 0:
                return {
                    "success": False,
                    "message": "Update failed",
                    "error": pull_result.stderr or "Could not pull latest changes",
                }
        else:
            # Production OTA flow (release tarball download)
            release_repo = os.environ.get(
                "PC1_UPDATE_GITHUB_REPO", "travmiller/paper-console"
            ).strip()
            expected_sha = os.environ.get("PC1_UPDATE_TARBALL_SHA256", "").strip().lower()

            try:
                _install_release_bundle(
                    project_root,
                    release_repo,
                    expected_sha=expected_sha,
                    include_prerelease=_should_include_prereleases(),
                )
            except Exception as e:
                logger.exception("Production OTA install failed")
                return {
                    "success": False,
                    "message": "OTA Download/Extract failed",
                    "error": str(e),
                }

        # Recreate the repo venv if needed and install dependencies there before restart.
        install_result = _install_update_dependencies(project_root, is_dev=is_dev)

        if install_result.returncode != 0:
            logger.error(
                "Dependency install after update failed: %s",
                (install_result.stderr or install_result.stdout or "").strip()[:500],
            )
            return {
                "success": False,
                "message": "Update failed",
                "error": "Dependency installation failed. The running service was left unchanged.",
            }

        if not is_dev:
            _repair_wifi_power_save_persistence()

        # Dev-mode convenience only: production releases must ship prebuilt web assets.
        web_dir = project_root / "web"
        if is_dev and web_dir.exists() and (web_dir / "package.json").exists():
            npm_exec = shutil.which("npm")
            if not npm_exec:
                logger.info(
                    "Skipping optional dev UI rebuild during update because npm is unavailable"
                )
            else:
                npm_ci_result = subprocess.run(
                    [npm_exec, "ci"],
                    cwd=web_dir,
                    capture_output=True,
                    timeout=120,
                    check=False,
                )
                if npm_ci_result.returncode != 0:
                    logger.warning(
                        "Optional UI npm ci failed during update: %s",
                        (npm_ci_result.stderr or npm_ci_result.stdout or "").strip()[
                            :500
                        ],
                    )
                npm_build_result = subprocess.run(
                    [npm_exec, "run", "build"],
                    cwd=web_dir,
                    capture_output=True,
                    timeout=120,
                    check=False,
                )
                if npm_build_result.returncode != 0:
                    logger.warning(
                        "Optional UI build failed during update: %s",
                        (npm_build_result.stderr or npm_build_result.stdout or "").strip()[
                            :500
                        ],
                    )

        # Restart the service
        _restart_pc1_service()

        return {
            "success": True,
            "message": "Update installed successfully!",
        }

    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "message": "Update timed out",
            "error": "The update process took too long. Please try again.",
        }
    except Exception as e:
        return {
            "success": False,
            "message": "Update failed",
            "error": str(e),
        }


@app.post(
    "/api/system/updates/convert-to-production",
    dependencies=[Depends(require_admin_access)],
)
async def convert_to_production_updates():
    """Convert a git-clone install into a production OTA install."""
    try:
        project_root = _get_project_root()
        if not (project_root / ".git").exists():
            return {
                "success": False,
                "message": "This unit already uses production OTA updates.",
            }

        release_repo = os.environ.get(
            "PC1_UPDATE_GITHUB_REPO", "travmiller/paper-console"
        ).strip()
        expected_sha = os.environ.get("PC1_UPDATE_TARBALL_SHA256", "").strip().lower()

        try:
            tag_name = _install_release_bundle(
                project_root,
                release_repo,
                expected_sha=expected_sha,
                include_prerelease=_should_include_prereleases(),
            )
        except Exception as e:
            logger.exception("Production conversion failed")
            return {
                "success": False,
                "message": "Conversion failed",
                "error": str(e),
            }

        install_result = _install_update_dependencies(project_root, is_dev=False)
        if install_result.returncode != 0:
            logger.error(
                "Dependency install after production conversion failed: %s",
                (install_result.stderr or install_result.stdout or "").strip()[:500],
            )
            return {
                "success": False,
                "message": "Conversion failed",
                "error": "Dependency installation failed. The running service was left unchanged.",
            }

        git_dir = project_root / ".git"
        if git_dir.exists():
            shutil.rmtree(git_dir)

        _restart_pc1_service()

        return {
            "success": True,
            "message": f"Converted to production updates using {tag_name}.",
        }
    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "message": "Conversion timed out",
            "error": "The conversion process took too long. Please try again.",
        }
    except Exception as e:
        return {
            "success": False,
            "message": "Conversion failed",
            "error": str(e),
        }


@app.get("/api/system/ssh/status")
async def get_ssh_status():
    """
    Get SSH service status and configuration.
    """
    try:
        if platform.system() != "Linux":
            return {
                "enabled": False,
                "available": False,
                "message": "SSH management is only available on Linux systems",
            }

        # Check if SSH service is enabled
        result = subprocess.run(
            ["systemctl", "is-enabled", "ssh"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        service_enabled = result.returncode == 0 and result.stdout.strip() in (
            "enabled",
            "enabled-runtime",
        )

        # Check if SSH service is active
        result_active = subprocess.run(
            ["systemctl", "is-active", "ssh"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        service_active = (
            result_active.returncode == 0 and result_active.stdout.strip() == "active"
        )

        # Get current username
        username = _get_system_username()

        # Get current IP address (useful as a fallback when mDNS is flaky)
        ip_address = wifi_manager.get_wifi_status().get("ip")

        # Check if raspi-config SSH is enabled (if on Raspberry Pi)
        raspi_ssh_enabled = None
        if _is_raspberry_pi:
            try:
                result_raspi = subprocess.run(
                    ["raspi-config", "nonint", "get_ssh"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                # raspi-config returns 0 if enabled, 1 if disabled
                raspi_ssh_enabled = result_raspi.returncode == 0
            except Exception:
                logger.debug("raspi-config SSH status probe failed", exc_info=True)

        return {
            "enabled": service_enabled,
            "active": service_active,
            "available": True,
            "username": username,
            "ip_address": ip_address,
            "raspi_config_enabled": raspi_ssh_enabled,
        }

    except Exception as e:
        return {
            "enabled": False,
            "active": False,
            "available": False,
            "error": str(e),
            "message": "Could not check SSH status",
        }


@app.post("/api/system/ssh/enable", dependencies=[Depends(require_admin_access)])
async def enable_ssh():
    """
    Enable SSH service.
    """
    try:
        if platform.system() != "Linux":
            return {
                "success": False,
                "message": "SSH management is only available on Linux systems",
            }

        # Enable SSH via systemctl
        result = subprocess.run(
            ["sudo", "systemctl", "enable", "ssh"],
            capture_output=True,
            text=True,
            timeout=10,
        )

        if result.returncode != 0:
            return {
                "success": False,
                "error": result.stderr,
                "message": "Failed to enable SSH service",
            }

        # Start SSH service if not running
        subprocess.run(
            ["sudo", "systemctl", "start", "ssh"],
            capture_output=True,
            text=True,
            timeout=10,
        )

        # Also enable via raspi-config if on Raspberry Pi
        if _is_raspberry_pi:
            try:
                subprocess.run(
                    ["sudo", "raspi-config", "nonint", "do_ssh", "0"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
            except Exception:
                logger.debug("raspi-config SSH enable command failed", exc_info=True)

        return {
            "success": True,
            "message": "SSH service enabled successfully",
        }

    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "message": "Error enabling SSH service",
        }


@app.post("/api/system/ssh/disable", dependencies=[Depends(require_admin_access)])
async def disable_ssh():
    """
    Disable SSH service.
    """
    try:
        if platform.system() != "Linux":
            return {
                "success": False,
                "message": "SSH management is only available on Linux systems",
            }

        # Stop SSH service
        subprocess.run(
            ["sudo", "systemctl", "stop", "ssh"],
            capture_output=True,
            text=True,
            timeout=10,
        )

        # Disable SSH service
        result = subprocess.run(
            ["sudo", "systemctl", "disable", "ssh"],
            capture_output=True,
            text=True,
            timeout=10,
        )

        if result.returncode != 0:
            return {
                "success": False,
                "error": result.stderr,
                "message": "Failed to disable SSH service",
            }

        # Also disable via raspi-config if on Raspberry Pi
        if _is_raspberry_pi:
            try:
                subprocess.run(
                    ["sudo", "raspi-config", "nonint", "do_ssh", "1"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
            except Exception:
                logger.debug("raspi-config SSH disable command failed", exc_info=True)

        return {
            "success": True,
            "message": "SSH service disabled successfully",
        }

    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "message": "Error disabling SSH service",
        }


def _get_system_username() -> str:
    return os.environ.get("USER") or os.environ.get("USERNAME") or "admin"


def _sync_device_password_to_system_user(new_password: str) -> Dict[str, object]:
    if platform.system() != "Linux":
        return {
            "synced": False,
            "username": None,
            "message": "System password sync is only available on Linux systems",
        }

    if not device_password.is_device_managed():
        return {
            "synced": False,
            "username": None,
            "message": "System password sync is disabled for unmanaged builds",
        }

    username = _get_system_username()
    password_input = f"{username}:{new_password}\n"
    result = subprocess.run(
        ["sudo", "chpasswd"],
        input=password_input,
        capture_output=True,
        text=True,
        timeout=10,
    )

    if result.returncode != 0:
        raise RuntimeError(
            "Failed to sync the Linux login password. Ensure the application has sudo privileges."
        )

    return {
        "synced": True,
        "username": username,
        "message": f"SSH login for '{username}' now uses the Device Password",
    }


def _restart_ap_mode_after_device_password_change() -> None:
    try:
        time.sleep(1)
        wifi_manager.stop_ap_mode()
        time.sleep(1)
        wifi_manager.start_ap_mode(retries=2)
    except Exception:
        logger.exception("Failed to restart AP mode after Device Password change")


class DevicePasswordChange(BaseModel):
    current_password: str
    new_password: str


@app.get("/api/system/device-password/status")
async def get_device_password_status():
    if platform.system() == "Linux" and device_password.is_device_managed():
        wifi_manager.ensure_managed_device_password_store()

    managed = device_password.is_device_managed()
    can_change = device_password.can_change_device_password()
    source = device_password.get_device_password_source()

    if source == "managed_file":
        status_label = "Managed on Device"
        message = (
            "Changing the Device Password updates settings login, setup WiFi, printed setup instructions, and SSH access."
        )
    elif source == "managed_fallback":
        status_label = "Built-in Device Password"
        if can_change:
            message = (
                "This PC-1 is currently using its built-in Device Password. Managed password storage is ready on this unit, "
                "so you can save your own password from settings and sync SSH access at the same time."
            )
        else:
            message = (
                "This PC-1 is using its built-in Device Password. Managed password storage has not been provisioned on this unit yet, "
                "so password changes and SSH sync are not available from settings."
            )
    elif source == "file":
        status_label = "Stored Locally"
        message = (
            "This build is using a locally stored Device Password file outside the managed device provisioning flow."
        )
    elif source == "env":
        status_label = "Development Override"
        message = (
            "This build is using a development Device Password override from the environment."
        )
    else:
        status_label = "Fallback Password"
        message = (
            "This build is using a fallback Device Password derived from the local machine."
        )

    return {
        "managed": managed,
        "can_change": can_change,
        "source": source,
        "status_label": status_label,
        "password_label": "Device Password",
        "ssh_sync_enabled": platform.system() == "Linux" and can_change,
        "ssh_username": _get_system_username() if platform.system() == "Linux" else None,
        "message": message,
    }


@app.post("/api/system/device-password", dependencies=[Depends(require_admin_access)])
async def change_device_password(
    password_data: DevicePasswordChange,
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
):
    """Change the canonical Device Password used by settings, setup WiFi, and SSH."""
    try:
        if platform.system() == "Linux" and device_password.is_device_managed():
            wifi_manager.ensure_managed_device_password_store()

        if not device_password.can_change_device_password():
            return {
                "success": False,
                "message": "Device Password changes are only available on managed PC-1 devices",
            }

        current_password = (password_data.current_password or "").strip()
        new_password = (password_data.new_password or "").strip()

        if not current_password or not verify_admin_password(current_password):
            return {
                "success": False,
                "message": "Current Device Password is incorrect",
            }

        if len(new_password) < 8:
            return {
                "success": False,
                "message": "Device Password must be at least 8 characters long",
            }

        if hmac.compare_digest(current_password, new_password):
            return {
                "success": False,
                "message": "New Device Password must be different from the current one",
            }

        previous_password = device_password.get_device_password()
        ap_mode_was_active = wifi_manager.is_ap_mode_active()

        try:
            device_password.set_device_password(new_password)
        except Exception as exc:
            return {
                "success": False,
                "error": str(exc),
                "message": "Failed to persist the new Device Password",
            }

        try:
            sync_result = _sync_device_password_to_system_user(new_password)
        except Exception as exc:
            try:
                device_password.set_device_password(previous_password)
            except Exception:
                logger.exception(
                    "Failed to restore the previous Device Password after SSH sync failure"
                )
                return {
                    "success": False,
                    "error": str(exc),
                    "message": "Failed to sync SSH access and could not restore the previous Device Password",
                }
            return {
                "success": False,
                "error": str(exc),
                "message": str(exc),
            }

        if ap_mode_was_active:
            background_tasks.add_task(_restart_ap_mode_after_device_password_change)

        clear_admin_session_cookie(
            response,
            secure=request.url.scheme == "https",
        )

        message_parts = ["Device Password changed successfully."]
        if sync_result.get("synced") and sync_result.get("message"):
            message_parts.append(sync_result["message"] + ".")
        if ap_mode_was_active:
            message_parts.append(
                "Setup WiFi is restarting. Reconnect using the new Device Password."
            )

        return {
            "success": True,
            "message": " ".join(message_parts),
            "reauth_required": True,
            "ssh_password_synced": bool(sync_result.get("synced")),
            "username": sync_result.get("username"),
            "ap_mode_restarting": ap_mode_was_active,
        }

    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "message": "Error changing Device Password",
        }


@app.post("/api/system/reboot", dependencies=[Depends(require_admin_access)])
async def reboot_device(background_tasks: BackgroundTasks):
    """Reboot the device to clear any stuck or unexpected hardware/software state."""
    if platform.system() != "Linux":
        return {"success": False, "message": "Reboot is only supported on Linux"}

    def _do_reboot():
        try:
            subprocess.run(
                ["sudo", "reboot"],
                check=False,
                capture_output=True,
                text=True,
                timeout=10,
            )
        except Exception:
            logger.exception("Reboot command failed")

    background_tasks.add_task(_do_reboot)
    return {"success": True, "message": "Device is rebooting"}


# --- LOCATION SEARCH API ---


@app.get("/api/location/system-default")
async def get_system_default_location():
    """
    Get default location based on system timezone.
    Reads the system timezone and suggests a location in that timezone.
    """
    try:
        system_timezone = None

        if platform.system() == "Linux":
            # Try timedatectl first (most reliable)
            try:
                result = subprocess.run(
                    ["timedatectl", "show", "-p", "Timezone", "--value"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                if result.returncode == 0 and result.stdout.strip():
                    system_timezone = result.stdout.strip()
            except Exception:
                logger.debug("timedatectl system-default lookup failed", exc_info=True)

            # Fallback to /etc/timezone
            if not system_timezone:
                try:
                    with open("/etc/timezone", "r") as f:
                        system_timezone = f.read().strip()
                except Exception:
                    logger.debug("/etc/timezone system-default lookup failed", exc_info=True)

        # Fallback to environment variable
        if not system_timezone:
            system_timezone = os.environ.get("TZ")

        if not system_timezone:
            return {
                "found": False,
                "message": "Could not detect system timezone",
            }

        # Find a default location for this timezone
        # Use major cities in each timezone as defaults
        timezone_to_default_location = {
            "America/New_York": {"city": "New York", "state": "NY", "zipcode": "10001"},
            "America/Chicago": {"city": "Chicago", "state": "IL", "zipcode": "60601"},
            "America/Denver": {"city": "Denver", "state": "CO", "zipcode": "80201"},
            "America/Phoenix": {"city": "Phoenix", "state": "AZ", "zipcode": "85001"},
            "America/Los_Angeles": {
                "city": "Los Angeles",
                "state": "CA",
                "zipcode": "90001",
            },
            "America/Anchorage": {
                "city": "Anchorage",
                "state": "AK",
                "zipcode": "99501",
            },
            "Pacific/Honolulu": {"city": "Honolulu", "state": "HI", "zipcode": "96801"},
            "America/Puerto_Rico": {
                "city": "San Juan",
                "state": "PR",
                "zipcode": "00901",
            },
        }

        # Try exact match first
        default = timezone_to_default_location.get(system_timezone)

        # If no exact match, try to find any location in the timezone
        if not default:
            # Search for locations in the timezone by looking up a common city
            # We'll use the timezone name to infer a location
            timezone_parts = system_timezone.split("/")
            if len(timezone_parts) >= 2:
                location_name = timezone_parts[-1].replace("_", " ")
                # Try searching for the location name
                results = location_lookup.search_locations(location_name, limit=1)
                if results:
                    result = results[0]
                    return {
                        "found": True,
                        "timezone": system_timezone,
                        "location": {
                            "name": result["name"],
                            "city": result["city"],
                            "state": result["state"],
                            "zipcode": result["zipcode"],
                            "latitude": result["latitude"],
                            "longitude": result["longitude"],
                            "timezone": result["timezone"],
                        },
                    }

            return {
                "found": False,
                "timezone": system_timezone,
                "message": f"Found timezone {system_timezone} but no default location available",
            }

        # Get full location details for the default
        location_result = location_lookup.get_location_by_zip(default["zipcode"])
        if location_result:
            return {
                "found": True,
                "timezone": system_timezone,
                "location": {
                    "name": location_result["name"],
                    "city": location_result["city"],
                    "state": location_result["state"],
                    "zipcode": location_result["zipcode"],
                    "latitude": location_result["latitude"],
                    "longitude": location_result["longitude"],
                    "timezone": location_result["timezone"],
                },
            }
        else:
            # Fallback: create location from default data
            state = default["state"]

            # Import the constants from location_lookup
            from app.location_lookup import STATE_TO_TIMEZONE, STATE_COORDINATES

            # Get timezone and coordinates from state
            timezone = STATE_TO_TIMEZONE.get(state, "America/New_York")
            coords = STATE_COORDINATES.get(state, (40.7128, -74.0060))
            lat, lon = coords

            return {
                "found": True,
                "timezone": system_timezone,
                "location": {
                    "name": default["city"],
                    "city": default["city"],
                    "state": state,
                    "zipcode": default["zipcode"],
                    "latitude": lat,
                    "longitude": lon,
                    "timezone": timezone,
                },
            }

    except Exception as e:
        return {
            "found": False,
            "error": str(e),
            "message": "Error detecting system location",
        }


@app.get("/api/location/search")
async def search_location(q: str, limit: int = 20, use_api: Optional[str] = None):
    """
    Search for locations by city name using the local GeoNames database.
    Returns location data with timezone and coordinates.
    """
    if not q or len(q.strip()) < 2:
        return {"results": []}

    query = q.strip()
    results = []

    # Check if API is requested (default to False - always use local database)
    use_api_enabled = False
    if use_api is not None:
        use_api_enabled = (
            use_api.lower() == "true" if isinstance(use_api, str) else bool(use_api)
        )

    # Try API first if explicitly requested (for future use or testing)
    if use_api_enabled:
        try:
            import requests
            import time
            from concurrent.futures import ThreadPoolExecutor

            # Use Nominatim API (free, no API key required)
            # Rate limit: 1 request per second - we'll respect this
            nominatim_url = "https://nominatim.openstreetmap.org/search"
            params = {
                "q": query,
                "format": "json",
                "limit": limit,
                "addressdetails": 1,
                "countrycodes": "us",  # Focus on US locations
            }
            headers = {
                "User-Agent": "Paper-Console/1.0 (PC-1 Thermal Printer)",  # Required by Nominatim
            }

            # Run blocking network request in thread pool to avoid blocking event loop
            def _fetch_location_api():
                return requests.get(
                    nominatim_url, params=params, headers=headers, timeout=3
                )

            loop = asyncio.get_event_loop()
            with ThreadPoolExecutor() as executor:
                response = await loop.run_in_executor(executor, _fetch_location_api)

            if response.status_code == 200:
                api_results = response.json()
                if api_results:
                    # Convert Nominatim results to our format
                    for item in api_results:
                        address = item.get("address", {})
                        city = (
                            address.get("city")
                            or address.get("town")
                            or address.get("village")
                            or address.get("municipality")
                            or ""
                        )
                        # Nominatim provides state_code (2-letter) or state (full name)
                        state = address.get("state_code", "") or address.get(
                            "state", ""
                        )
                        zipcode = address.get("postcode", "")

                        # Convert full state name to abbreviation if needed
                        if state and len(state) > 2:
                            # Map common full state names to abbreviations
                            state_name_to_code = {
                                "Alabama": "AL",
                                "Alaska": "AK",
                                "Arizona": "AZ",
                                "Arkansas": "AR",
                                "California": "CA",
                                "Colorado": "CO",
                                "Connecticut": "CT",
                                "Delaware": "DE",
                                "Florida": "FL",
                                "Georgia": "GA",
                                "Hawaii": "HI",
                                "Idaho": "ID",
                                "Illinois": "IL",
                                "Indiana": "IN",
                                "Iowa": "IA",
                                "Kansas": "KS",
                                "Kentucky": "KY",
                                "Louisiana": "LA",
                                "Maine": "ME",
                                "Maryland": "MD",
                                "Massachusetts": "MA",
                                "Michigan": "MI",
                                "Minnesota": "MN",
                                "Mississippi": "MS",
                                "Missouri": "MO",
                                "Montana": "MT",
                                "Nebraska": "NE",
                                "Nevada": "NV",
                                "New Hampshire": "NH",
                                "New Jersey": "NJ",
                                "New Mexico": "NM",
                                "New York": "NY",
                                "North Carolina": "NC",
                                "North Dakota": "ND",
                                "Ohio": "OH",
                                "Oklahoma": "OK",
                                "Oregon": "OR",
                                "Pennsylvania": "PA",
                                "Rhode Island": "RI",
                                "South Carolina": "SC",
                                "South Dakota": "SD",
                                "Tennessee": "TN",
                                "Texas": "TX",
                                "Utah": "UT",
                                "Vermont": "VT",
                                "Virginia": "VA",
                                "Washington": "WA",
                                "West Virginia": "WV",
                                "Wisconsin": "WI",
                                "Wyoming": "WY",
                                "District of Columbia": "DC",
                                "Puerto Rico": "PR",
                                "Virgin Islands": "VI",
                                "Guam": "GU",
                                "American Samoa": "AS",
                                "Northern Mariana Islands": "MP",
                            }
                            state = state_name_to_code.get(
                                state, state[:2].upper() if len(state) >= 2 else ""
                            )

                        # Only include US locations with city and valid 2-letter state code
                        if city and state and len(state) == 2:
                            # Get timezone from state
                            from app.location_lookup import (
                                STATE_TO_TIMEZONE,
                                STATE_COORDINATES,
                            )

                            timezone = STATE_TO_TIMEZONE.get(state, "America/New_York")
                            coords = STATE_COORDINATES.get(state, (40.7128, -74.0060))

                            # Use actual coordinates from API
                            lat = float(item.get("lat", coords[0]))
                            lon = float(item.get("lon", coords[1]))

                            display_name = f"{city}, {state}"
                            if zipcode:
                                display_name = f"{city}, {state} {zipcode}"

                            result = {
                                "id": f"{zipcode}-{city}-{state}-{item.get('place_id', '')}",
                                "name": display_name,
                                "zipcode": zipcode,
                                "city": city,
                                "state": state,
                                "latitude": lat,
                                "longitude": lon,
                                "timezone": timezone,
                            }
                            results.append(result)

                            if len(results) >= limit:
                                break

                    if results:
                        return {"results": results, "source": "api"}
        except Exception as e:
            # API failed, fall back to local database
            print(f"Location API search failed: {e}, falling back to local database")

    # Fall back to local database (works offline)
    local_results = location_lookup.search_locations(query, limit=limit)
    if local_results:
        return {"results": local_results, "source": "local"}

    return {"results": [], "source": "none"}


# --- MODULE MANAGEMENT API ---


@app.get("/api/module-types")
async def get_module_types():
    """
    Returns all available module types from the registry.

    This endpoint enables the frontend to dynamically discover what module
    types are available without hardcoding them. Each module type includes:
    - id: The module type identifier (e.g., "weather", "quotes")
    - label: Human-readable name for the UI
    - description: Brief description of what the module does
    - icon: Icon name for the UI
    - offline: Whether the module works without internet
    - category: Grouping category for UI organization
    - configSchema: JSON schema for config form generation (optional)
    """
    return {"moduleTypes": list_module_types()}


@app.get("/api/modules", dependencies=[Depends(require_admin_access)])
async def list_modules():
    """List all module instances."""
    return {"modules": settings.modules}


def _normalize_text_module_config(module: ModuleInstance) -> None:
    """Ensure text modules use content_doc and strip legacy markdown content."""
    if module.type != "text":
        return

    config = module.config if isinstance(module.config, dict) else {}

    content_doc = config.get("content_doc")
    is_valid_doc = (
        isinstance(content_doc, dict)
        and content_doc.get("type") == "doc"
        and isinstance(content_doc.get("content"), list)
    )

    if not is_valid_doc:
        legacy_content = config.get("content")
        if isinstance(legacy_content, str) and legacy_content:
            lines = legacy_content.split("\n")
            paragraphs = []
            for line in lines:
                if line.strip():
                    paragraphs.append(
                        {"type": "paragraph", "content": [{"type": "text", "text": line}]}
                    )
                else:
                    paragraphs.append({"type": "paragraph"})
            config["content_doc"] = {
                "type": "doc",
                "content": paragraphs or [{"type": "paragraph"}],
            }
        else:
            config["content_doc"] = {"type": "doc", "content": [{"type": "paragraph"}]}

    config.pop("content", None)
    module.config = config

def _convert_and_resize_image_module_config(module: ModuleInstance) -> None:
    """Compact uploaded image data before storing it in config.json."""
    if module.type != "image" or not module.config:
        return

    image_data = module.config.get("image_data")
    if isinstance(image_data, str) and image_data.startswith("data:"):
        from app.modules.print_image import resize_and_convert_image

        module.config["image_data"] = resize_and_convert_image(image_data)


@app.post("/api/modules", dependencies=[Depends(require_admin_access)])
@settings_transaction
async def create_module(module: ModuleInstance, background_tasks: BackgroundTasks):
    """Create a new module instance."""
    global settings

    # If no ID provided, generate one
    if not module.id:
        module.id = str(uuid.uuid4())

    _normalize_text_module_config(module)
    print_webhook_service.normalize_module_config(
        settings.modules,
        module,
        generate_token_if_missing=True,
    )
    _convert_and_resize_image_module_config(module)
    print_webhook_service.validate_endpoint_uniqueness(
        settings.modules,
        module.id,
        module,
    )
    settings.modules[module.id] = module
    background_tasks.add_task(slack_manager.reconcile)

    return {"message": "Module created", "module": module}


@app.post("/api/modules/preview", dependencies=[Depends(require_admin_access)])
async def preview_module(module: ModuleInstance):
    """Render a module's receipt as a PNG without printing or saving anything.

    The editor sends the settings as they are now (saved or not). Online modules use their
    last good result, so a preview never waits on the internet.
    """
    from starlette.concurrency import run_in_threadpool
    import app.preview as receipt_preview

    module_def = get_module_def(module.type)
    if not module_def:
        raise HTTPException(status_code=404, detail="Unknown module type")
    if module_def.interactive:
        raise HTTPException(status_code=422, detail="Interactive modules can't be previewed")

    module = module.model_copy(deep=True)
    module.id = module.id or "preview"
    _normalize_text_module_config(module)

    def _render():
        return receipt_preview.render_png(
            lambda capture: execute_module(module, target=capture),
            max_lines=getattr(settings, "max_print_lines", 200),
        )

    png = await run_in_threadpool(_render)
    if not png:
        return Response(status_code=204)
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "no-store"})


@app.get("/api/modules/{module_id}", dependencies=[Depends(require_admin_access)])
async def get_module(module_id: str):
    """Get a specific module instance."""
    module = settings.modules.get(module_id)
    if not module:
        raise HTTPException(status_code=404, detail="Module not found")
    return module


@app.put("/api/modules/{module_id}", dependencies=[Depends(require_admin_access)])
@settings_transaction
async def update_module(
    module_id: str, module: ModuleInstance, background_tasks: BackgroundTasks
):
    """Update a module instance."""
    global settings
    import app.config as config_module

    if module_id not in settings.modules:
        raise HTTPException(status_code=404, detail="Module not found")

    # Ensure ID matches
    module.id = module_id
    # Schedules are owned by POST /api/modules/{id}/schedule; a stale editor
    # payload must not wipe or resurrect them.
    module.schedule_rules = list(settings.modules[module_id].schedule_rules)
    _normalize_text_module_config(module)
    print_webhook_service.normalize_module_config(settings.modules, module)
    _convert_and_resize_image_module_config(module)
    print_webhook_service.validate_endpoint_uniqueness(
        settings.modules,
        module_id,
        module,
    )
    settings.modules[module_id] = module

    # Update module-level reference so modules that access app.config.settings will see the update
    config_module.settings = settings

    background_tasks.add_task(slack_manager.reconcile)

    return {"message": "Module updated", "module": module}


@app.delete("/api/modules/{module_id}", dependencies=[Depends(require_admin_access)])
@settings_transaction
async def delete_module(module_id: str, background_tasks: BackgroundTasks):
    """Delete a module instance."""
    global settings

    if module_id not in settings.modules:
        raise HTTPException(status_code=404, detail="Module not found")

    # Check if module is assigned to any channels
    assigned_channels = []
    for pos, channel in settings.channels.items():
        if channel.modules:
            for assignment in channel.modules:
                if assignment.module_id == module_id:
                    assigned_channels.append(pos)

    if assigned_channels:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot delete module: it is assigned to channels {assigned_channels}. Remove it from channels first.",
        )

    deleted = settings.modules.pop(module_id)
    if deleted.type == "webhook":
        # Its saved answer goes with it, unless another module sends the same request.
        webhook.forget_reply(
            deleted.config,
            keep_for=[m.config for m in settings.modules.values() if m.type == "webhook"],
        )
    background_tasks.add_task(slack_manager.reconcile)

    return {"message": "Module deleted"}


@app.get(
    "/api/modules/{module_id}/adventure-progress",
    dependencies=[Depends(require_admin_access)],
)
async def get_adventure_progress(module_id: str):
    """Where the player stands in each story of an Adventure module."""
    module = settings.modules.get(module_id)
    if not module or module.type != "adventure":
        raise HTTPException(status_code=404, detail="Adventure module not found")

    from app.modules.adventure import story_progress

    return {"stories": story_progress(module_id)}


@app.post(
    "/api/modules/{module_id}/actions/{action}",
    dependencies=[Depends(require_admin_access)],
)
async def execute_module_action(
    module_id: str, action: str, payload: Optional[Dict] = Body(None)
):
    """
    Execute a module-specific action.

    Supported actions depend on the module type.
    """
    if module_id not in settings.modules:
        raise HTTPException(status_code=404, detail="Module not found")

    module = settings.modules[module_id]

    if module.type == "adventure" and action == "restart":
        from app.modules.adventure import restart_story

        story_id = (payload or {}).get("story")
        if not story_id or not restart_story(module_id, story_id):
            raise HTTPException(status_code=400, detail="Unknown story")
        return {"message": "Story restarted"}

    raise HTTPException(
        status_code=400,
        detail=f"Unknown action '{action}' for module type '{module.type}'",
    )


@app.post("/api/channels/{position}/modules", dependencies=[Depends(require_admin_access)])
@settings_transaction
async def assign_module_to_channel(
    position: int,
    module_id: str,
    background_tasks: BackgroundTasks,
    order: Optional[int] = None,
):
    """Assign a module to a channel."""
    global settings

    if position < 1 or position > 8:
        raise HTTPException(status_code=400, detail="Position must be 1-8")

    if module_id not in settings.modules:
        raise HTTPException(status_code=404, detail="Module not found")

    # Get or create channel config
    if position not in settings.channels:
        settings.channels[position] = ChannelConfig(modules=[])

    channel = settings.channels[position]

    # Ensure modules list exists
    if not channel.modules:
        channel.modules = []

    # Check if module is already assigned
    if any(a.module_id == module_id for a in channel.modules):
        raise HTTPException(
            status_code=400, detail="Module already assigned to this channel"
        )

    # Determine order (default to end)
    if order is None:
        order = max([a.order for a in channel.modules], default=-1) + 1

    # Add assignment
    channel.modules.append(ChannelModuleAssignment(module_id=module_id, order=order))

    return {"message": "Module assigned to channel", "channel": channel}


@app.delete(
    "/api/channels/{position}/modules/{module_id}",
    dependencies=[Depends(require_admin_access)],
)
@settings_transaction
async def remove_module_from_channel(
    position: int, module_id: str, background_tasks: BackgroundTasks
):
    """Remove a module from a channel."""
    global settings

    if position not in settings.channels:
        raise HTTPException(status_code=404, detail="Channel not found")

    channel = settings.channels[position]

    if not channel.modules:
        raise HTTPException(
            status_code=404, detail="Module not assigned to this channel"
        )

    # Remove assignment
    channel.modules = [a for a in channel.modules if a.module_id != module_id]

    return {"message": "Module removed from channel", "channel": channel}


@app.post(
    "/api/channels/{position}/modules/reorder",
    dependencies=[Depends(require_admin_access)],
)
@settings_transaction
async def reorder_channel_modules(
    position: int, module_orders: Dict[str, int], background_tasks: BackgroundTasks
):
    """Reorder modules within a channel. module_orders is {module_id: new_order}."""
    global settings

    if position not in settings.channels:
        raise HTTPException(status_code=404, detail="Channel not found")

    channel = settings.channels[position]

    if not channel.modules:
        raise HTTPException(status_code=400, detail="Channel has no modules")

    # Update orders
    for assignment in channel.modules:
        if assignment.module_id in module_orders:
            assignment.order = module_orders[assignment.module_id]


    return {"message": "Modules reordered", "channel": channel}


@app.post(
    "/api/channels/{position}/schedule",
    dependencies=[Depends(require_admin_access)],
)
@settings_transaction
async def update_channel_schedule(
    position: int,
    background_tasks: BackgroundTasks,
    payload: object = Body(...),
):
    """Update the print schedule for a channel.

    Accepted payloads:
    - Current: {"rules": [{"expression": "30 8 * * 1-5", "enabled": true}]}
    - Legacy:  ["08:30", "18:00"] (HH:MM list, converted to cron rules)
    """
    global settings

    if position not in settings.channels:
        settings.channels[position] = ChannelConfig(modules=[])

    channel = settings.channels[position]

    try:
        if isinstance(payload, list):
            times = [str(item).strip() for item in payload if str(item).strip()]
            rule_payloads = legacy_schedule_to_rules(sorted(set(times)))
        elif isinstance(payload, dict):
            rules_value = payload.get("rules", [])
            if not isinstance(rules_value, list):
                raise ValueError("'rules' must be an array")
            rule_payloads = normalize_schedule_rules(
                [dict(rule) for rule in rules_value]
            )
        else:
            raise ValueError("Schedule payload must be an array or object")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    channel.schedule_rules = [ScheduleRule(**rule) for rule in rule_payloads]
    # Legacy HH:MM list is superseded once cron rules are written.
    channel.schedule = []


    return {
        "message": "Schedule updated",
        "channel": channel,
        "schedule_preview": _schedule_preview_lines(channel, limit=8),
    }


@app.post(
    "/api/modules/{module_id}/schedule",
    dependencies=[Depends(require_admin_access)],
)
@settings_transaction
async def update_module_schedule(
    module_id: str,
    background_tasks: BackgroundTasks,
    payload: object = Body(...),
):
    """Update a module's own print schedule.

    Payload: {"rules": [{"expression": "30 8 * * 1-5", "enabled": true}]}
    """
    module = settings.modules.get(module_id)
    if not module:
        raise HTTPException(status_code=404, detail="Module not found")

    try:
        if not isinstance(payload, dict):
            raise ValueError("Schedule payload must be an object")
        rules_value = payload.get("rules", [])
        if not isinstance(rules_value, list):
            raise ValueError("'rules' must be an array")
        rule_payloads = normalize_schedule_rules([dict(rule) for rule in rules_value])
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    module.schedule_rules = [ScheduleRule(**rule) for rule in rule_payloads]


    return {"message": "Schedule updated", "module": module}


# --- EVENT ROUTER ---


def execute_module(
    module: ModuleInstance, *, scheduled: bool = False, target=None
) -> bool:
    """Print one module's receipt. Returns True if successful, False if failed.

    ``target`` is the printer to draw on; it defaults to the real one (previews pass a
    capture printer).
    """
    out = target if target is not None else printer
    module_type = module.type
    config = module.config or {}
    module_name = module.name or module_type.upper()

    # Handle disabled modules
    if module_type == "off":
        return True  # Disabled modules are "successful" (intentionally empty)

    try:
        # Special handling for modules with Pydantic config classes
        # These require config to be parsed into specific types before calling
        if module_type == "webhook":
            action_config = WebhookConfig(**config)
            webhook.run_webhook(action_config, out, module_name)
            return True

        elif module_type == "text":
            text_config = TextConfig(**config)
            text.format_text_receipt(out, text_config, module_name)
            return True

        elif module_type == "calendar":
            cal_config = CalendarConfig(**config)
            calendar.format_calendar_receipt(out, cal_config, module_name)
            return True

        elif module_type == "email":
            # Email has special handling - fetch emails first, then format
            emails = email_client.fetch_emails(config)
            email_client.format_email_receipt(
                out, messages=emails, config=config, module_name=module_name
            )
            return True

        # Use registry for all other modules
        module_def = get_module_def(module_type)
        if module_def:
            import inspect

            # Most modules use (printer, config, module_name). Interactive
            # modules can opt into the real instance ID for per-module state.
            params = inspect.signature(module_def.execute_fn).parameters
            accepts_kwargs = any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
            )
            execute_kwargs = {}
            if "module_id" in params or accepts_kwargs:
                execute_kwargs["module_id"] = module.id
            if "scheduled" in params or accepts_kwargs:
                execute_kwargs["scheduled"] = scheduled
            if execute_kwargs:
                module_def.execute_fn(
                    out,
                    config,
                    module_name,
                    **execute_kwargs,
                )
            else:
                module_def.execute_fn(out, config, module_name)
            return True
        else:
            # Unknown module type
            receipt.print_top(out, module_name or "Module")
            print_notice(out, "PC-1 doesn't know this kind of module.", "Check its settings, or update PC-1.")
            return False

    except Exception as e:
        # Log the error for debugging
        logging.error(f"Error executing module '{module_type}': {e}")
        # Print a friendly error message. The module may have printed its top
        # already, so the notice names it instead of printing another top.
        print_notice(out, f"Couldn't print {module_name or 'this'}.", "Check its settings, or try again later.")
        return False


async def trigger_channel(position: int, *, scheduled: bool = False):
    """
    Executes all modules assigned to a specific channel position.
    Runs blocking printer operations in a thread pool to avoid blocking the event loop.
    """
    import asyncio
    from concurrent.futures import ThreadPoolExecutor
    from app.selection_mode import exit_selection_mode

    # Cancel any active interactive mode when a new channel is triggered
    exit_selection_mode()

    def _do_print():
        """Synchronous function that does the actual printing work."""
        # Instant tactile feedback - tiny paper blip (2 dots, ~0.01")
        if hasattr(printer, "blip"):
            printer.blip()

        # Reset printer buffer at start of print job (for invert mode)
        # Also set max lines limit
        max_lines = getattr(settings, "max_print_lines", 200)
        if hasattr(printer, "reset_buffer"):
            printer.reset_buffer(max_lines)

        channel = settings.channels.get(position)

        # Handle empty or unconfigured channels
        if not channel or not channel.modules:
            receipt.print_top(printer, f"Channel {position}", icon="list")
            print_notice(printer, "This channel is empty.", "Visit http://pc-1.local to set it up.", icon="list")

            # Flush buffer to print
            if hasattr(printer, "flush_buffer"):
                printer.flush_buffer()
            return

        # Sort modules by order
        sorted_modules = sorted(channel.modules, key=lambda m: m.order)

        # Separate standard and interactive modules
        from app.module_registry import get_module

        standard_modules = []
        interactive_modules = []

        for assignment in sorted_modules:
            module = settings.modules.get(assignment.module_id)
            if module:
                module_def = get_module(module.type)
                if module_def and getattr(module_def, "interactive", False):
                    interactive_modules.append(module)
                else:
                    standard_modules.append(module)

        # 1. Execute all standard modules first
        for module in standard_modules:
            execute_module(module, scheduled=scheduled)

            # Separator between modules (unless it's the last standard one)
            if module != standard_modules[-1]:
                printer.feed(2)

            # Check for max lines exceeded
            if (
                hasattr(printer, "is_max_lines_exceeded")
                and printer.is_max_lines_exceeded()
            ):
                if hasattr(printer, "flush_buffer"):
                    printer.flush_buffer()
                receipt.print_footer(printer, "This receipt reached its length limit. Change it in Settings.")

                # Flush again for the message
                if hasattr(printer, "flush_buffer"):
                    printer.flush_buffer()
                return

        # 2. Handle Interactive Modules
        if not interactive_modules:
            # Done
            pass

        elif len(interactive_modules) == 1:
            # Single interactive module - run it directly
            if standard_modules:
                printer.feed(2)  # Separator from previous content
            execute_module(interactive_modules[0], scheduled=scheduled)

        else:
            # Multiple interactive modules - show selection menu
            if standard_modules:
                printer.feed(2)

            receipt.print_top(printer, "Pick an app", icon="list")

            # Print menu options; 8 is reserved for Cancel
            receipt.print_choices(printer, [(i, m.name) for i, m in enumerate(interactive_modules[:7], 1)])
            receipt.print_divider(printer)
            receipt.print_choice(printer, 8, "Cancel")
            receipt.print_caption(printer, "Turn the dial, press the button")

            if hasattr(printer, "flush_buffer"):
                printer.flush_buffer()

            # Enter special selection mode to choose the app
            from app.selection_mode import enter_selection_mode, exit_selection_mode

            def handle_app_selection(dial_position: int):
                # Position 8 = Cancel
                if dial_position == 8:
                    exit_selection_mode()
                    # Print cancellation message
                    from app.hardware import printer as hw_printer

                    if hasattr(hw_printer, "reset_buffer"):
                        hw_printer.reset_buffer()
                    receipt.print_top(hw_printer, "Cancelled", icon="x")
                    if hasattr(hw_printer, "flush_buffer"):
                        hw_printer.flush_buffer()
                    return

                # Check valid selection index (1-based)
                idx = dial_position - 1
                if 0 <= idx < len(interactive_modules):
                    # Valid selection - Exit menu selection mode first
                    exit_selection_mode()

                    # Execute the chosen module
                    # This module will then likely enter its OWN selection mode
                    target_module = interactive_modules[idx]

                    # We need to run this on the main thread via execute_module,
                    # but we are currently in the selection callback (potentially thread pool).
                    # Actually, execute_module just queues prints or runs logic.
                    # The tricky part is the adventure module expects to be called to PRINT content
                    # and enters its OWN selection mode.

                    # We can directly call execute_module from here.
                    # IMPORTANT: The printer buffer needs reset? Maybe.
                    from app.hardware import printer as hw_printer

                    if hasattr(hw_printer, "reset_buffer"):
                        hw_printer.reset_buffer()

                    execute_module(target_module, scheduled=scheduled)

                    if hasattr(hw_printer, "flush_buffer"):
                        hw_printer.flush_buffer()

                else:
                    # Invalid selection
                    # Ideally we'd re-print or just beep, but for now we do nothing
                    pass

            # Register the callback
            # We use a special ID to indicate this is the channel meta-menu
            valid_positions = set(range(1, min(len(interactive_modules), 7) + 1))
            valid_positions.add(8)
            enter_selection_mode(
                handle_app_selection,
                f"channel-menu-{position}",
                valid_positions=valid_positions,
            )

            # Return early since we've handled the printing/logic
            return

        if hasattr(printer, "flush_buffer"):
            printer.flush_buffer()

        # Flush buffer to actually print. The printer driver applies a fixed
        # post-print cutter feed after each job.
        if hasattr(printer, "flush_buffer"):
            printer.flush_buffer()

    try:
        # Run blocking printer operations in thread pool to avoid blocking event loop
        loop = asyncio.get_event_loop()
        with ThreadPoolExecutor() as executor:
            await loop.run_in_executor(executor, _do_print)
    finally:
        # Always mark print as complete (thread-safe)
        clear_print_reservation(clear_hold=False)


async def trigger_current_channel():
    """
    The Core Logic:
    Reads the dial position and executes all modules assigned to that channel.
    """
    position = dial.read_position()
    await trigger_channel(position)


@app.post("/action/trigger", dependencies=[Depends(require_admin_access)])
async def manual_trigger():
    """Simulates pressing the big brass button."""
    if not try_begin_print_job(debounce=False):
        raise HTTPException(status_code=409, detail="Print already in progress")

    try:
        await trigger_current_channel()
    finally:
        clear_print_reservation(clear_hold=False)
    return {"message": "Triggered"}


@app.post("/debug/cancel-print", dependencies=[Depends(require_admin_access)])
async def debug_cancel_print():
    """Request the same safe cancellation used by the three-second button hold."""
    if not request_print_cancel():
        raise HTTPException(status_code=409, detail="No print is currently in progress")
    return {"message": "Print cancellation requested"}


@app.post("/action/dial/{position}", dependencies=[Depends(require_admin_access)])
async def set_dial(position: int):
    """Simulates turning the physical rotary switch."""
    if position < 1 or position > 8:
        raise HTTPException(status_code=400, detail="Position must be 1-8")

    dial.set_position(position)
    return {"message": f"Dial turned to {position}"}


@app.post(
    "/action/print-channel/{position}",
    dependencies=[Depends(require_admin_access)],
)
async def print_channel(position: int, background_tasks: BackgroundTasks):
    """Set dial position and trigger print atomically. Returns immediately while print runs in background."""
    logger = logging.getLogger(__name__)

    if position < 1 or position > 8:
        raise HTTPException(status_code=400, detail="Position must be 1-8")

    if not try_begin_print_job(debounce=False):
        raise HTTPException(status_code=409, detail="Print already in progress")

    # Run print in background and return immediately
    # trigger_channel handles errors and clears print_in_progress in its finally block
    background_tasks.add_task(trigger_channel, position)
    return {"message": f"Printing channel {position}"}


# --- DEBUG / VIRTUAL HARDWARE CONTROLS ---


@app.post(
    "/debug/print-module/{module_id}",
    dependencies=[Depends(require_admin_access)],
)
async def print_module(module_id: str, background_tasks: BackgroundTasks):
    """Forces a specific module instance to print (for testing)."""
    module = settings.modules.get(module_id)
    if not module:
        raise HTTPException(status_code=404, detail="Module not found")

    if not try_begin_print_job(debounce=False):
        raise HTTPException(status_code=409, detail="Print already in progress")

    # Run print in background and return immediately
    # print_module_direct handles errors and clears print_in_progress in its finally block
    background_tasks.add_task(print_module_direct, module_id)
    return {"message": f"Printing module '{module.name}'"}


async def print_module_direct(module_id: str, *, scheduled: bool = False):
    """Internal function to print a single module with proper buffer setup.
    Runs blocking printer operations in a thread pool to avoid blocking the event loop.
    """
    import asyncio
    from concurrent.futures import ThreadPoolExecutor
    from app.selection_mode import exit_selection_mode

    # Cancel any active interactive mode
    exit_selection_mode()

    def _do_print():
        """Synchronous function that does the actual printing work."""
        module = settings.modules.get(module_id)
        if not module:
            return

        # Instant tactile feedback - tiny paper blip (2 dots, ~0.01")
        if hasattr(printer, "blip"):
            printer.blip()

        # Reset printer buffer at start of print job (for invert mode)
        # Also set max lines limit
        max_lines = getattr(settings, "max_print_lines", 200)
        if hasattr(printer, "reset_buffer"):
            printer.reset_buffer(max_lines)

        # Execute the module
        execute_module(module, scheduled=scheduled)

        # Flush buffer to actually print. The printer driver applies a fixed
        # post-print cutter feed after each job.
        if hasattr(printer, "flush_buffer"):
            printer.flush_buffer()

    try:
        # Run blocking printer operations in thread pool to avoid blocking event loop
        loop = asyncio.get_event_loop()
        with ThreadPoolExecutor() as executor:
            await loop.run_in_executor(executor, _do_print)
    finally:
        # Always mark print as complete (thread-safe)
        clear_print_reservation(clear_hold=False)

def _print_print_webhook_job_sync(module_id: str, job: dict) -> dict:
    return print_webhook_service.print_job(
        modules=settings.modules,
        printer=printer,
        max_print_lines=getattr(settings, "max_print_lines", 200),
        module_id=module_id,
        job=job,
    )


# ?wait=true holds the request at most this long, under nginx's 60 s
# proxy timeout. A receipt still printing then gets 202 and finishes alone.
PRINT_WEBHOOK_WAIT_SECONDS = 50.0

# Strong references to waited jobs, so a 202-after-timeout job is not
# garbage-collected while it is still printing.
_print_webhook_wait_tasks: set = set()


async def _run_print_webhook_print_job(module_id: str, job: dict) -> dict:
    """Print a reserved Print Endpoint job, then release the reservation.

    Never raises: failures are logged here and returned as a status, because
    a background job has no client to report them to.
    """
    started = time.monotonic()
    try:
        result = await asyncio.to_thread(_print_print_webhook_job_sync, module_id, job)
    except PrinterPaperOutError as exc:
        logger.warning("Print Endpoint job for module_id=%s not printed: out of paper", module_id)
        result = {"status": "paper_out", "partial": exc.bytes_written > 0}
    except Exception as exc:  # noqa: BLE001
        logger.exception("Print Endpoint job failed for module_id=%s", module_id)
        result = {"status": "error", "detail": str(exc) or type(exc).__name__}
    finally:
        clear_print_reservation(clear_hold=False)
    if not isinstance(result, dict):
        result = {"status": "printed"}
    result["seconds"] = round(time.monotonic() - started, 1)
    return result


_PRINT_WEBHOOK_RESULT_STATUS_CODES = {
    "printed": 200,
    "cancelled": 409,
    "paper_out": 503,
    "error": 500,
}


def _wants_print_webhook_wait(request: Request) -> bool:
    value = (request.query_params.get("wait") or "").strip().lower()
    return value in ("1", "true", "yes")


@app.get("/agents.txt", response_class=PlainTextResponse)
async def agent_guide(request: Request):
    """Plain-text guide for AI agents: where to print and how to write for paper."""
    try:
        dial_position = dial.read_position()
    except Exception:
        dial_position = None
    return agent_guide_module.build_agent_guide(
        base_url=str(request.base_url),
        modules=settings.modules,
        channels=settings.channels,
        dial_position=dial_position,
        printer=printer,
    )


@app.post("/hook/{endpoint_path:path}")
async def receive_print_webhook(
    endpoint_path: str,
    request: Request,
    background_tasks: BackgroundTasks,
):
    try:
        dial_position = dial.read_position()
    except Exception:
        logger.exception("Could not read dial position while checking webhook channel gate")
        dial_position = None

    target = print_webhook_service.resolve_incoming_target(
        modules=settings.modules,
        channels=settings.channels,
        endpoint_path=endpoint_path,
        request=request,
        dial_position=dial_position,
    )
    body = await print_webhook_service.read_limited_request_body(request)
    prepared_job = print_webhook_service.finalize_incoming_job(
        target=target,
        content_type=request.headers.get("content-type", ""),
        body=body,
    )

    # Jobs run after the 202, so refuse up front what is certain to fail.
    # This reads the cached paper state only; it sends nothing to the printer.
    if getattr(printer, "paper_out", False) is True:
        raise HTTPException(status_code=503, detail="Printer is out of paper")

    if not try_begin_print_job(debounce=False):
        raise HTTPException(status_code=423, detail="Printer is already busy")

    if not _wants_print_webhook_wait(request):
        background_tasks.add_task(
            _run_print_webhook_print_job,
            prepared_job.module_id,
            prepared_job.job,
        )
        return Response(
            content='{"message":"Print request accepted"}',
            status_code=202,
            media_type="application/json",
        )

    # ?wait=true: report how the receipt actually ended. The job is shielded
    # so a slow print or a dropped client never cancels it mid-receipt.
    task = asyncio.create_task(
        _run_print_webhook_print_job(prepared_job.module_id, prepared_job.job)
    )
    _print_webhook_wait_tasks.add(task)
    task.add_done_callback(_print_webhook_wait_tasks.discard)
    try:
        result = await asyncio.wait_for(asyncio.shield(task), PRINT_WEBHOOK_WAIT_SECONDS)
    except asyncio.TimeoutError:
        return JSONResponse(
            {"status": "printing", "detail": "Still printing; check /api/printer/status"},
            status_code=202,
        )
    return JSONResponse(
        result,
        status_code=_PRINT_WEBHOOK_RESULT_STATUS_CODES.get(result.get("status"), 500),
    )


class SlackTestRequest(BaseModel):
    bot_token: str = ""
    app_token: str = ""


@app.post("/api/slack/test", dependencies=[Depends(require_admin_access)])
async def test_slack(payload: SlackTestRequest):
    """Validate a Slack bot/app token pair without touching live connections."""
    return await slack_manager.test_credentials(payload.bot_token, payload.app_token)


@app.post("/debug/test-webhook", dependencies=[Depends(require_admin_access)])
async def test_webhook(action: WebhookConfig):
    """
    Executes a custom webhook immediately for testing.
    Pass the webhook configuration in the body.
    Runs blocking operations in a thread pool to avoid blocking the event loop.
    """
    from concurrent.futures import ThreadPoolExecutor

    def _run_webhook():
        webhook.run_webhook(action, printer, module_name=None)

    try:
        loop = asyncio.get_event_loop()
        with ThreadPoolExecutor() as executor:
            await loop.run_in_executor(executor, _run_webhook)
    except Exception as e:
        logger = logging.getLogger(__name__)
        logger.error(f"Error in test_webhook: {e}", exc_info=True)
        raise HTTPException(
            status_code=500, detail=f"Webhook execution failed: {str(e)}"
        )

    return {"message": "Webhook executed"}


def _preview_webhook_sync(config: dict):
    import requests
    import json

    action = WebhookConfig(**config)
    url = action.url
    json_path = action.json_path

    if not url:
        return {"success": False, "error": "URL is required"}

    try:
        response = webhook.request_webhook_response(action)

        if response.status_code >= 400:
            return {
                "success": False,
                "error": f"HTTP {response.status_code}: {response.text[:200]}",
                "status_code": response.status_code,
            }

        # The receipt preview above the form draws this answer from now on.
        webhook.remember_reply(action, response)

        content_type = (response.headers.get("content-type") or "").split(";", 1)[
            0
        ].strip().lower()
        if content_type.startswith("image/"):
            try:
                import base64
                import io
                from PIL import Image

                with Image.open(io.BytesIO(response.content)) as image:
                    image.load()
                    dimensions = f"{image.width}x{image.height}"
                    # Dithered to black and white the way the printer does it, so
                    # this shows the dots that will print, not the colour photo.
                    preview_image = webhook._prepare_image_for_print(image).convert("1")
                    preview_buffer = io.BytesIO()
                    preview_image.save(preview_buffer, format="PNG")
                preview_data_url = (
                    "data:image/png;base64,"
                    f"{base64.b64encode(preview_buffer.getvalue()).decode('ascii')}"
                )
            except Exception:
                dimensions = "unknown size"
                preview_data_url = ""
            return {
                "success": True,
                "content": f"Image response: {content_type} ({dimensions})",
                "content_type": "image",
                "preview_data_url": preview_data_url,
                "status_code": response.status_code,
            }

        # Parse response
        try:
            data = response.json()
        except Exception:
            # Not JSON, return as text
            return {
                "success": True,
                "content": response.text[:500],
                "content_type": "text",
                "status_code": response.status_code,
            }

        # Extract value at json_path if specified
        if json_path:
            # The same lookup the print uses, so 0, false and nested values count too.
            value = webhook._json_path_value(data, json_path)
            if value is not None and value != {}:
                return {
                    "success": True,
                    "content": (
                        json.dumps(value, indent=2, ensure_ascii=False)[:500]
                        if isinstance(value, (dict, list))
                        else str(value)
                    ),
                    "content_type": "extracted",
                    "json_path": json_path,
                    "status_code": response.status_code,
                }
            return {
                "success": False,
                "error": f"Path '{json_path}' not found in response",
                "raw_response": json.dumps(data, indent=2)[:500],
                "status_code": response.status_code,
            }

        # Return full JSON response
        return {
            "success": True,
            "content": json.dumps(data, indent=2)[:500],
            "content_type": "json",
            "status_code": response.status_code,
        }

    except requests.exceptions.Timeout:
        return {"success": False, "error": "Request timed out (10s limit)"}
    except requests.exceptions.ConnectionError:
        return {
            "success": False,
            "error": "Could not connect to server. Check the URL.",
        }
    except Exception as e:
        return {"success": False, "error": str(e)}


@app.post("/api/webhook/test", dependencies=[Depends(require_admin_access)])
async def preview_webhook(config: dict):
    """
    Tests a webhook configuration and returns the response without printing.
    Useful for validating webhook setup before actual use.
    """

    try:
        return await asyncio.to_thread(_preview_webhook_sync, config)
    except Exception as e:
        return {"success": False, "error": str(e)}


# --- CAPTIVE PORTAL (Auto-launch setup page) ---


CAPTIVE_PORTAL_REDIRECT_URL = "http://10.42.0.1/"
CAPTIVE_PORTAL_CACHE_BYPASS_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
    "Expires": "0",
}


def _captive_portal_is_active() -> bool:
    """Return True when the local setup AP is active."""
    try:
        return wifi_manager.is_ap_mode_active()
    except Exception:
        return False


def _captive_portal_redirect() -> RedirectResponse:
    """Redirect probe clients to the setup UI with no-cache headers."""
    response = RedirectResponse(url=CAPTIVE_PORTAL_REDIRECT_URL, status_code=302)
    for header_name, header_value in CAPTIVE_PORTAL_CACHE_BYPASS_HEADERS.items():
        response.headers[header_name] = header_value
    return response


def _captive_portal_response(
    *,
    content: str = "",
    status_code: int = 200,
    media_type: str = "text/plain",
) -> Response:
    response = Response(content=content, status_code=status_code, media_type=media_type)
    for header_name, header_value in CAPTIVE_PORTAL_CACHE_BYPASS_HEADERS.items():
        response.headers[header_name] = header_value
    return response


@app.get("/hotspot-detect.html")
@app.get("/library/test/success.html")
@app.get("/success.html")
async def captive_apple():
    """iOS/macOS captive portal detection - redirect to setup page."""
    if _captive_portal_is_active():
        return _captive_portal_redirect()
    return _captive_portal_response(
        content="<!DOCTYPE html><html><head><title>Success</title></head><body>Success</body></html>",
        media_type="text/html",
    )


@app.get("/generate_204")
@app.get("/gen_204")
@app.get("/mobile/status.php")
async def captive_android():
    """Android captive portal detection - redirect to setup page."""
    if _captive_portal_is_active():
        return _captive_portal_redirect()
    return _captive_portal_response(status_code=204)


@app.get("/connecttest.txt")
async def captive_windows_connect_test():
    """Windows 10+ captive portal detection."""
    if _captive_portal_is_active():
        return _captive_portal_redirect()
    return _captive_portal_response(content="Microsoft Connect Test")


@app.get("/ncsi.txt")
async def captive_windows_ncsi():
    """Windows 8.1 and earlier captive portal detection."""
    if _captive_portal_is_active():
        return _captive_portal_redirect()
    return _captive_portal_response(content="Microsoft NCSI")


@app.get("/redirect")
async def captive_windows_redirect():
    """Windows passive connectivity redirect target."""
    if _captive_portal_is_active():
        return _captive_portal_redirect()
    return _captive_portal_response(status_code=204)


@app.get("/success.txt")
@app.get("/canonical.html")
async def captive_other():
    """Generic captive portal detection used by various clients."""
    if _captive_portal_is_active():
        return _captive_portal_redirect()
    return _captive_portal_response(content="success\n")


@app.get("/check_network_status.txt")
async def captive_networkmanager():
    """NetworkManager/Linux captive portal detection."""
    if _captive_portal_is_active():
        return _captive_portal_redirect()
    return _captive_portal_response(content="NetworkManager is online\n")


@app.get("/links", response_class=HTMLResponse)
async def todays_links():
    """The page a digest receipt's QR code opens: the stories it listed, as links."""
    from app.links_page import render_links_html

    return HTMLResponse(render_links_html())


# --- STATIC FILES (FRONTEND) ---

# Mount the built React app
# Ensure 'web/dist' exists (run 'npm run build' in web/ directory first)
if os.path.exists("web/dist"):
    app.mount("/assets", StaticFiles(directory="web/dist/assets"), name="assets")

    # Serve fonts directory with explicit MIME type
    if os.path.exists("web/dist/fonts"):

        @app.get("/fonts/{font_path:path}")
        async def serve_font(font_path: str):
            font_file_path = os.path.join("web/dist/fonts", font_path)
            if os.path.exists(font_file_path):
                # Determine MIME type based on file extension
                if font_path.endswith(".woff2"):
                    return FileResponse(font_file_path, media_type="font/woff2")
                elif font_path.endswith(".woff"):
                    return FileResponse(font_file_path, media_type="font/woff")
                elif font_path.endswith(".ttf"):
                    return FileResponse(font_file_path, media_type="font/ttf")
                elif font_path.endswith(".otf"):
                    return FileResponse(font_file_path, media_type="font/otf")
            raise HTTPException(status_code=404, detail="Font not found")

    # Serve favicon explicitly
    @app.get("/favicon.svg")
    async def serve_favicon():
        return FileResponse("web/dist/favicon.svg", media_type="image/svg+xml")

    # Serve index.html for the root and any client-side routes
    @app.get("/{full_path:path}")
    async def serve_frontend(full_path: str):
        # If path starts with api/, let it fall through to API routes
        # Fonts are handled by the mount above, so they won't reach here
        if (
            full_path.startswith("api/")
            or full_path.startswith("docs")
            or full_path.startswith("openapi.json")
        ):
            raise HTTPException(status_code=404, detail="Not found")

        # Otherwise serve the React app
        return FileResponse("web/dist/index.html")

else:
    print("[WARNING] web/dist directory not found. Frontend will not be served.")
