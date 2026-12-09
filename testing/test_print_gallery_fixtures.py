"""Regression tests for snapshot gallery fixture data."""

from datetime import date
import importlib.util
from pathlib import Path

from app.config import CalendarConfig
from app.drivers.printer_mock import PrinterDriver
from app.modules import calendar as calendar_module
from app.modules import email_client
from app.modules import history as history_module
from PIL import Image


def _load_render_all_prints_module():
    script_path = Path(__file__).resolve().parent / "render_all_prints.py"
    spec = importlib.util.spec_from_file_location(
        "render_all_prints_test_module", script_path
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_snapshot_defaults_fill_blank_modules():
    render_all_prints = _load_render_all_prints_module()

    history_config = render_all_prints._apply_snapshot_defaults("history", {})
    text_config = render_all_prints._apply_snapshot_defaults(
        "text",
        {"content_doc": {"type": "doc", "content": [{"type": "paragraph"}]}},
    )
    calendar_config = render_all_prints._apply_snapshot_defaults("calendar", {})
    email_config = render_all_prints._apply_snapshot_defaults("email", {})

    assert history_config["reference_date"] == render_all_prints.SNAPSHOT_HISTORY_DATE
    assert render_all_prints.text._doc_has_visible_content(text_config["content_doc"])
    assert "BEGIN:VCALENDAR" in calendar_config["mock_ics_content"]
    assert calendar_config["view_mode"] == "month"
    assert email_config["mock_messages"][0]["subject"] == "Hi Grandma"


def test_calendar_view_mode_snapshots_force_day_and_week(monkeypatch, tmp_path):
    render_all_prints = _load_render_all_prints_module()
    captured = []

    def _fake_execute_module(module, printer, include_interactive):  # noqa: ARG001
        captured.append(
            (
                module.name,
                module.config["view_mode"],
                module.config["ical_sources"],
                module.config["mock_ics_content"],
            )
        )
        printer.captured_bitmaps.append(Image.new("1", (8, 8), 1))
        return True

    monkeypatch.setattr(render_all_prints, "_execute_module", _fake_execute_module)

    for view_mode in render_all_prints.ADDITIONAL_CALENDAR_VIEW_MODE_SNAPSHOTS:
        saved = render_all_prints._render_calendar_view_mode_snapshot(
            view_mode=view_mode,
            out_dir=tmp_path,
            include_interactive=True,
            max_lines=200,
        )
        assert saved.name == f"module_type_calendar_{view_mode}.png"

    assert [(item[0], item[1], item[2]) for item in captured] == [
        ("Calendar (Day)", "day", []),
        ("Calendar (Week)", "week", []),
    ]
    assert all("BEGIN:VCALENDAR" in item[3] for item in captured)


class _TextPrinter:
    """Collects the words of each printed block, line by line."""

    width = 42
    PRINTER_WIDTH_DOTS = 384

    def __init__(self):
        self.lines = []

    def print_block(self, render, space_after=0, text=""):  # noqa: ARG002
        render(self.PRINTER_WIDTH_DOTS)
        self.lines.extend(str(text).split("\n"))

    def print_space(self, dots):  # noqa: ARG002
        return None

    def print_text(self, text, style="regular"):  # noqa: ARG002
        self.lines.append(str(text))

    def print_caption(self, text):
        self.lines.append(str(text))

    def print_body(self, text):
        self.lines.append(str(text))

    @property
    def text(self):
        return "\n".join(self.lines)


def test_calendar_day_view_prints_agenda_list(monkeypatch):
    today = date(2026, 5, 12)

    monkeypatch.setattr(calendar_module, "current_date", lambda: today)

    events = {
        today: [
            {
                "time": "All Day",
                "summary": "Library pickup day",
                "sort_key": "00:00",
                "datetime": None,
                "is_all_day": True,
            },
            {
                "time": "9:30 AM",
                "summary": (
                    "Mock calendar event with a very long descriptive title "
                    "that should be handed to the printer as one paragraph"
                ),
                "sort_key": "09:30",
                "datetime": None,
                "is_all_day": False,
            }
        ]
    }

    printer = _TextPrinter()
    calendar_module._print_calendar_day_view(printer, [today], events)

    assert printer.lines[0].startswith("Today")
    assert "All day Library pickup day" in printer.lines
    assert (
        "9:30 AM Mock calendar event with a very long descriptive title "
        "that should be handed to the printer as one paragraph"
    ) in printer.lines


def test_calendar_week_and_month_views_do_not_truncate_normal_long_titles(monkeypatch):
    today = date(2026, 5, 12)
    long_title = (
        "Mock calendar event with a descriptive title that is longer than "
        "one thermal printer line but should still be preserved"
    )

    monkeypatch.setattr(calendar_module, "current_date", lambda: today)

    events = {
        today: [
            {
                "time": "9:30 AM",
                "summary": long_title,
                "sort_key": "09:30",
                "datetime": None,
                "is_all_day": False,
            }
        ]
    }

    week = _TextPrinter()
    calendar_module._print_calendar_week_view(week, [today], events)
    assert f"9:30 AM {long_title}" in week.lines

    month = _TextPrinter()
    calendar_module._print_calendar_month_view(month, [today], events)
    assert "MAY 2026" in month.lines
    assert long_title in month.text


def test_calendar_event_titles_have_high_safety_cap():
    title = "A" * (calendar_module.MAX_EVENT_TITLE_CHARS + 20)

    rendered = calendar_module._event_title(title)

    assert len(rendered) == calendar_module.MAX_EVENT_TITLE_CHARS
    assert rendered.endswith("...")


def test_snapshot_email_defaults_override_live_credentials_with_mock():
    render_all_prints = _load_render_all_prints_module()

    email_config = render_all_prints._apply_snapshot_defaults(
        "email",
        {
            "email_user": "real@example.com",
            "email_password": "secret",
            "email_host": "imap.example.com",
        },
    )

    assert email_config["mock_messages"][0]["subject"] == "Hi Grandma"


def test_calendar_receipt_accepts_mock_ics_content(monkeypatch, capsys):
    today = date(2026, 5, 12)
    monkeypatch.setattr(calendar_module, "current_date", lambda: today)
    monkeypatch.setattr(
        calendar_module,
        "parse_events",
        lambda ics_content, days_to_show, timezone_str, **kwargs: {  # noqa: ARG005
            today: [
                {
                    "time": "10:30 AM",
                    "summary": "Mock calendar event",
                    "sort_key": "10:30",
                    "datetime": None,
                    "is_all_day": False,
                }
            ]
        },
    )

    ics = "\r\n".join(
        [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "BEGIN:VEVENT",
            f"DTSTART:{today.strftime('%Y%m%d')}T103000",
            "SUMMARY:Mock calendar event",
            "END:VEVENT",
            "END:VCALENDAR",
            "",
        ]
    )
    printer = PrinterDriver()

    calendar_module.format_calendar_receipt(
        printer,
        CalendarConfig(mock_ics_content=ics, view_mode="month"),
        "Calendar",
    )

    output = capsys.readouterr().out
    assert "Mock calendar event" in output


def test_fetch_emails_returns_mock_messages_without_imap(monkeypatch):
    called = {"imap": False}

    def _unexpected_imap(*args, **kwargs):  # noqa: ARG001
        called["imap"] = True
        raise AssertionError("IMAP should not be used for mock gallery messages")

    monkeypatch.setattr(email_client.imaplib, "IMAP4_SSL", _unexpected_imap)

    messages = email_client.fetch_emails(
        {
            "mock_messages": [
                {
                    "from": "Mom <mom@example.com>",
                    "subject": "Bring tea to Grandma",
                    "body": "Can you drop off the chamomile tea tonight?",
                }
            ]
        }
    )

    assert called["imap"] is False
    assert messages == [
        {
            "from": "Mom <mom@example.com>",
            "subject": "Bring tea to Grandma",
            "body": "Can you drop off the chamomile tea tonight?",
        }
    ]


def test_history_reference_date_uses_target_day(monkeypatch):
    captured = {}

    def _fake_events(target_date):
        captured["target_date"] = target_date
        return [
            "1969: First event",
            "1970: Second event",
            "1971: Third event",
        ]

    monkeypatch.setattr(history_module, "get_events_for_date", _fake_events)

    printer = _TextPrinter()
    history_module.format_history_receipt(
        printer,
        {"reference_date": "1969-07-20", "count": 2},
        "On This Day",
    )

    assert captured["target_date"] == date(1969, 7, 20)
    assert "JULY 20" in printer.lines  # the top's date
    assert "1969" in printer.lines and "First event" in printer.lines  # the lead event
    assert "1970 Second event" in printer.lines
    assert "Third event" not in printer.text
