import logging
from typing import Any, Dict, Optional

from app.config import SlackConfig
from app.drivers.printer_mock import PrinterDriver
from app.module_registry import register_module
from app.receipt_notices import print_not_set_up
from app.receipt import print_divider, print_row, print_top

logger = logging.getLogger(__name__)

STATUS_LABELS = {
    "connected": "Connected",
    "connecting": "Connecting...",
    "error": "Connection error",
    "disconnected": "Not connected",
    "duplicate": "Duplicate tokens",
    "unconfigured": "Not configured",
}


@register_module(
    type_id="slack",
    label="Slack",
    description="Print Slack DMs, links, and images sent to your bot",
    icon="slack-logo",
    offline=False,
    category="utilities",
    config_schema={
        "type": "object",
        "description": "Prints Slack DMs, links and pictures sent to your bot, even when the dial is on another channel.",
        "properties": {
            "setup_help": {"type": "null", "title": "How to connect Slack"},
            "bot_token": {
                "type": "string",
                "title": "Bot token",
                "description": "Under OAuth & Permissions.",
            },
            "app_token": {
                "type": "string",
                "title": "App token",
                "description": "Under Basic Information, with connections:write.",
            },
            "connection_test": {"type": "null", "title": ""},
            "auto_print_messages": {
                "type": "boolean",
                "title": "Print incoming messages",
                "description": "DMs to the bot print as they arrive.",
                "default": True,
            },
            "allowed_user_ids": {
                "type": "string",
                "title": "Only these people",
                "description": "Slack member IDs, separated by commas. Blank means everyone in the workspace.",
            },
        },
    },
    ui_schema={
        "setup_help": {"ui:widget": "slack-help"},
        "bot_token": {"ui:section": "Tokens", "ui:widget": "password", "ui:placeholder": "xoxb-…"},
        "app_token": {"ui:widget": "password", "ui:placeholder": "xapp-…"},
        "connection_test": {"ui:widget": "slack-test"},
        "auto_print_messages": {"ui:section": "Printing"},
        "allowed_user_ids": {"ui:optional": True, "ui:placeholder": "U0123ABC, U0456DEF"},
    },
)
def format_slack_receipt(
    printer: PrinterDriver,
    config: Optional[Dict[str, Any]] = None,
    module_name: str = None,
    module_id: str = None,
) -> None:
    """Status receipt for the print button: connection state and usage hint."""
    if isinstance(config, SlackConfig):
        cfg = config
    else:
        cfg = SlackConfig(**(config or {}))
    module_name = module_name or "SLACK"

    print_top(printer, module_name, icon="slack-logo")

    if not cfg.bot_token.strip() or not cfg.app_token.strip():
        print_not_set_up(printer, "your Slack bot and app tokens")
        return

    status = _lookup_status(module_id)
    state = status.get("status", "disconnected")
    print_row(printer, "Status", STATUS_LABELS.get(state, state))
    if status.get("team"):
        print_row(printer, "Workspace", status["team"])
    if status.get("bot"):
        print_row(printer, "Bot", f"@{status['bot']}")
    if status.get("detail"):
        printer.print_caption(str(status["detail"]))

    print_divider(printer)
    if state == "connected":
        if cfg.auto_print_messages:
            printer.print_body("Send the bot a direct message to print it.")
        else:
            printer.print_caption("Printing incoming messages is off.")
        printer.print_caption("/channels lists the dial's channels. /channel N prints channel N.")
    else:
        printer.print_caption("Check the tokens in Settings, then save to reconnect.")


def _lookup_status(module_id: Optional[str]) -> Dict[str, Any]:
    if not module_id:
        return {}
    try:
        from app import slack_manager

        return slack_manager.get_module_status(module_id)
    except Exception:  # noqa: BLE001
        logger.debug("Could not read Slack status", exc_info=True)
        return {}
