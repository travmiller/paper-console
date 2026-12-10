from datetime import datetime

from app.config import format_print_datetime
from app.drivers.printer_serial import PrinterDriver


def test_longest_date_line_fits_one_receipt_line():
    driver = PrinterDriver(width=32, init_serial=False)
    font = driver._get_font("light")
    longest = format_print_datetime(datetime(2026, 9, 30, 22, 45), time_format="12h")
    assert longest == "Wednesday, Sep 30, 2026 · 10:45 PM"
    assert driver._wrap_text_by_width(longest, font, driver._get_content_width()) == [longest]


def test_date_line_fits_in_24_hour_format_and_every_weight():
    driver = PrinterDriver(width=32, init_serial=False)
    longest = format_print_datetime(datetime(2026, 9, 30, 22, 45), time_format="24h")
    assert longest == "Wednesday, Sep 30, 2026 · 22:45"
    for style in ("light", "regular", "bold"):
        font = driver._get_font(style)
        twelve = format_print_datetime(datetime(2026, 9, 30, 22, 45), time_format="12h")
        assert driver._wrap_text_by_width(twelve, font, driver._get_content_width()) == [twelve]


def test_only_the_first_top_in_a_print_shows_the_date():
    from datetime import datetime

    from app import receipt
    from app.drivers.printer_mock import PrinterDriver

    printer = PrinterDriver()
    tops = []
    printer.print_block = lambda render, space_after=0, text="": tops.append(text)
    now = datetime(2026, 12, 9, 7, 30)

    printer.reset_buffer()
    receipt.print_top(printer, "Weather", now=now)
    receipt.print_top(printer, "Sudoku", tag="Easy", now=now)
    receipt.print_top(printer, "Quotes", now=now)
    printer.flush_buffer()
    receipt.print_top(printer, "Weather", now=now)  # the next press

    assert tops[0] == "WEATHER\nWED DEC 9 7:30 AM"
    assert tops[1] == "SUDOKU\nEASY"
    assert tops[2] == "QUOTES\n"
    assert tops[3] == "WEATHER\nWED DEC 9 7:30 AM"
