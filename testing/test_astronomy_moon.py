"""Moon phase rendering regression tests."""

from datetime import datetime

import pytz

from app.modules.astronomy import MOON_HATCH_PITCH, draw_moon_phase_image, get_moon_phase_text, moon_info

NEW_YORK = pytz.timezone("America/New_York")


def _lit_fraction_in_disc(phase_value: float, size: int = 64) -> float:
    """Share of the disc that's lit, measured on the rows the shadow hatching uses."""
    image = draw_moon_phase_image(phase_value, size)
    pixels = image.load()

    center_x = size // 2
    center_y = size // 2
    radius = max(2, (size // 2) - 2)

    lit_pixels = 0
    total_pixels = 0
    for py in range(size):
        for px in range(size):
            dx = px - center_x
            dy = py - center_y
            if dx * dx + dy * dy > (radius - 2) ** 2 or dy % MOON_HATCH_PITCH >= 2:
                continue

            total_pixels += 1
            lit_pixels += 1 if pixels[px, py] else 0

    return lit_pixels / total_pixels if total_pixels else 0.0


def _lit_centroid_x(phase_value: float, size: int = 64) -> float:
    image = draw_moon_phase_image(phase_value, size)
    pixels = image.load()

    center_x = size // 2
    center_y = size // 2
    radius = max(2, (size // 2) - 2)

    lit_count = 0
    x_sum = 0.0
    for py in range(size):
        for px in range(size):
            dx = px - center_x
            dy = py - center_y
            if dx * dx + dy * dy > (radius - 2) ** 2 or dy % MOON_HATCH_PITCH >= 2:
                continue

            if pixels[px, py]:
                lit_count += 1
                x_sum += dx / radius

    return x_sum / lit_count if lit_count else 0.0


def test_new_moon_is_mostly_dark():
    new_lit = _lit_fraction_in_disc(0.0)
    full_lit = _lit_fraction_in_disc(14.0)
    assert new_lit < 0.40
    assert full_lit - new_lit > 0.50


def test_full_moon_is_mostly_lit():
    assert _lit_fraction_in_disc(14.0) > 0.85


def test_quarter_moons_are_near_half_lit():
    new_lit = _lit_fraction_in_disc(0.0)
    full_lit = _lit_fraction_in_disc(14.0)
    first_quarter_lit = _lit_fraction_in_disc(7.0)
    last_quarter_lit = _lit_fraction_in_disc(21.0)

    assert 0.40 <= first_quarter_lit <= 0.62
    assert 0.40 <= last_quarter_lit <= 0.62
    assert new_lit < first_quarter_lit < full_lit
    assert new_lit < last_quarter_lit < full_lit


def test_waxing_and_waning_sides_are_distinct():
    assert _lit_centroid_x(7.0) > 0.15
    assert _lit_centroid_x(21.0) < -0.15


def test_moon_events_match_published_times():
    # Published: new moon 2026-12-09 00:52 UTC, full moon 2026-12-24 01:28 UTC.
    info = moon_info(NEW_YORK.localize(datetime(2026, 12, 8, 12, 0)))
    assert info["next_new"].strftime("%Y-%m-%d %H") == "2026-12-08 19"
    assert info["next_full"].strftime("%Y-%m-%d %H") == "2026-12-23 20"
    assert get_moon_phase_text(info["fraction"]) == "New Moon"
    assert info["illumination"] <= 1


def test_moon_phase_names_through_the_cycle():
    assert get_moon_phase_text(0.12) == "Waxing Crescent"
    assert get_moon_phase_text(0.25) == "First Quarter"
    assert get_moon_phase_text(0.40) == "Waxing Gibbous"
    assert get_moon_phase_text(0.50) == "Full Moon"
    assert get_moon_phase_text(0.62) == "Waning Gibbous"
    assert get_moon_phase_text(0.75) == "Last Quarter"
    assert get_moon_phase_text(0.88) == "Waning Crescent"
