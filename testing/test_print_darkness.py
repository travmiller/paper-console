import time
from types import SimpleNamespace

import pytest
from PIL import Image

import app.config
from app.config import Settings
from app.drivers.printer_serial import PrinterDriver

from test_printer_transport import _FakeSerial, _make_driver


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda *_: None)


def _prepare_flush(driver, monkeypatch):
    driver.max_lines = 0
    driver._max_lines_hit = False
    driver.cutter_feed_dots = 0
    monkeypatch.setattr(
        driver, "_render_unified_bitmap", lambda ops: Image.new("1", (384, 24), 1)
    )
    monkeypatch.setattr(driver, "wait_for_idle", lambda *a, **k: None)
    monkeypatch.setattr(driver, "check_paper", lambda: "ok")


def _driver():
    driver = _make_driver(_FakeSerial())
    driver.print_buffer = []
    return driver


def test_settings_default_to_normal_and_map_unknown_levels_to_normal():
    assert Settings().print_darkness == "normal"
    assert Settings(print_darkness="darker").print_darkness == "darker"
    # A level from a newer release must not fail validation (that would
    # discard the whole config file); it falls back to normal.
    assert Settings(print_darkness="scorched").print_darkness == "normal"
    assert Settings(print_darkness=None).print_darkness == "normal"


def test_dark_preset_sends_heat_and_density_commands():
    driver = _driver()

    driver.apply_print_darkness("dark")

    assert bytes(driver.ser.written) == bytes([0x1B, 0x37, 11, 120, 40, 0x12, 0x23, 0x4A])


def test_preset_is_sent_only_when_it_changes():
    driver = _driver()

    driver.apply_print_darkness("darker")
    sent = len(driver.ser.written)
    driver.apply_print_darkness("darker")

    assert len(driver.ser.written) == sent


def test_returning_to_normal_resets_printer_to_factory_heat():
    driver = _driver()
    driver.apply_print_darkness("dark")
    driver.ser.written.clear()

    driver.apply_print_darkness("normal")

    written = bytes(driver.ser.written)
    assert written.startswith(b"\x1b\x40")
    assert b"\x1c\x2e" in written  # ASCII mode re-applied after the reset


def test_normal_sends_nothing_when_printer_is_already_at_factory_heat():
    driver = _driver()

    driver.apply_print_darkness("normal")

    assert driver.ser.written == bytearray()


def test_flush_applies_the_configured_darkness_before_the_bitmap(monkeypatch):
    monkeypatch.setattr(app.config, "settings", SimpleNamespace(print_darkness="darker"))
    driver = _driver()
    _prepare_flush(driver, monkeypatch)

    driver.reset_buffer(200)
    driver.print_buffer = [("text", "hello")]
    driver.flush_buffer()

    written = bytes(driver.ser.written)
    preset = bytes([0x1B, 0x37, 11, 180, 40])
    assert preset in written
    assert written.index(preset) < written.index(b"\x1d\x76\x30\x00")
    assert driver.max_lines == 200


def test_unknown_level_falls_back_to_normal():
    driver = _driver()
    driver.apply_print_darkness("dark")
    driver.ser.written.clear()

    driver.apply_print_darkness("bogus")

    assert bytes(driver.ser.written).startswith(b"\x1b\x40")


def _write_config(tmp_path, data):
    import json

    path = tmp_path / "config.json"
    path.write_text(json.dumps(data))
    return str(path)


def test_old_config_without_darkness_loads_with_everything_else(tmp_path):
    from app.config import _try_load_config_file

    path = _write_config(
        tmp_path, {"timezone": "Europe/Paris", "max_print_lines": 120, "theme": "dark"}
    )

    loaded = _try_load_config_file(path)

    assert loaded is not None
    assert loaded.print_darkness == "normal"
    assert loaded.timezone == "Europe/Paris"
    assert loaded.max_print_lines == 120


def test_config_with_unknown_darkness_keeps_the_rest_of_the_file(tmp_path):
    from app.config import _try_load_config_file

    path = _write_config(
        tmp_path,
        {"timezone": "Europe/Paris", "max_print_lines": 120, "print_darkness": "darkest"},
    )

    loaded = _try_load_config_file(path)

    assert loaded is not None  # not discarded for the backup or defaults
    assert loaded.print_darkness == "normal"
    assert loaded.max_print_lines == 120
