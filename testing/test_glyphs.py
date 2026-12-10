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


def test_smart_quotes_curl_prose():
    from app.glyphs import smart_quotes

    assert smart_quotes('She said "hi" and it\'s fine') == "She said “hi” and it’s fine"
    assert smart_quotes("back in the '90s") == "back in the ’90s"


def test_smart_quotes_know_shortened_words():
    from app.glyphs import smart_quotes

    assert smart_quotes("rock 'n' roll") == "rock ’n’ roll"
    assert smart_quotes("wait 'til dawn, then get 'em") == "wait ’til dawn, then get ’em"
    assert smart_quotes("a 'nice' day") == "a ‘nice’ day"


def test_monospaced_text_keeps_straight_quotes():
    from app import receipt_draw as rd

    assert printable_text('{"name": "it\'s"}', rd.font("mono", 18)) == '{"name": "it\'s"}'
