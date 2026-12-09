from app.drivers.printer_serial import PrinterDriver
from app.glyphs import has_glyph, printable_text


def test_keeps_characters_the_font_draws():
    text = "27.8°C — “Hi,” it’s a café • ← → ↑ ↓ ✓ ж"
    assert printable_text(text) == text


def test_missing_glyphs_get_plain_stand_ins():
    assert not has_glyph("★")
    assert printable_text("★ PERFECT ENDING ★") == "* PERFECT ENDING *"
    assert printable_text("⚠ Disk high") == "! Disk high"
    assert printable_text("☐ milk ☑ eggs") == "[ ] milk [x] eggs"


def test_drops_invisible_and_unknown_characters():
    zero_width, bom, nbsp = chr(0x200B), chr(0xFEFF), chr(0xA0)
    assert printable_text(f"a{zero_width}b{bom}c") == "abc"
    assert printable_text(f"tab\there{nbsp}nbsp") == "tab here nbsp"
    assert printable_text("line\r\nnext\rlast") == "line\nnext\nlast"
    assert printable_text("ok " + chr(0x1F600)) == "ok "


def test_driver_sanitize_keeps_degree_sign():
    driver = PrinterDriver(width=32, init_serial=False)
    assert driver._sanitize_text("27.8°C") == "27.8°C"
