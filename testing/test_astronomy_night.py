from datetime import date, datetime

import pytest
import pytz
from astral import LocationInfo

from app.modules.astronomy import (
    draw_event_row,
    draw_night_dial,
    moon_note,
    season_start,
    sky_events,
    sun_night,
)

NEW_YORK = LocationInfo("New York", "US", "America/New_York", 40.7128, -74.006)
SYDNEY = LocationInfo("Sydney", "AU", "Australia/Sydney", -33.8688, 151.2093)
OSLO = LocationInfo("Oslo", "NO", "Europe/Oslo", 59.9139, 10.7522)


@pytest.mark.parametrize(
    "year, longitude, expected",
    [
        (2026, 0, datetime(2026, 3, 20, 14, 46)),
        (2026, 90, datetime(2026, 6, 21, 8, 24)),
        (2026, 180, datetime(2026, 9, 23, 0, 5)),
        (2026, 270, datetime(2026, 12, 21, 20, 50)),
    ],
)
def test_season_start_is_within_an_hour(year, longitude, expected):
    found = season_start(year, longitude)
    assert abs((found - pytz.utc.localize(expected)).total_seconds()) < 3600


def test_sky_events_in_new_york_before_the_solstice():
    tz = pytz.timezone(NEW_YORK.timezone)
    events = sky_events(tz.localize(datetime(2026, 12, 9, 21, 30)), NEW_YORK, tz)
    assert len(events) <= 4
    assert [when for when, _ in events] == sorted(when for when, _ in events)
    texts = dict(events)
    assert texts[date(2026, 12, 13)].startswith("Geminid meteors peak")
    assert texts[date(2026, 12, 21)].startswith("Winter solstice. Shortest day")
    assert texts[date(2026, 12, 23)] == "Full Cold Moon."


def test_sky_events_flip_seasons_south_of_the_equator():
    tz = pytz.timezone(SYDNEY.timezone)
    events = dict(sky_events(tz.localize(datetime(2026, 12, 9, 21, 30)), SYDNEY, tz))
    assert any(text.startswith("Summer solstice. Longest day") for text in events.values())
    assert "Full moon." in events.values()


def test_night_dial_after_sunset_and_before_sunrise():
    tz = pytz.timezone(NEW_YORK.timezone)
    evening = sun_night(tz.localize(datetime(2026, 12, 9, 21, 30)), NEW_YORK, tz)
    early = sun_night(tz.localize(datetime(2026, 12, 10, 5, 50)), NEW_YORK, tz)
    assert evening["sunset"] == early["sunset"]
    assert evening["sunset"] < evening["dark"] < evening["light"] < evening["sunrise"]
    assert draw_night_dial(evening, 384).size == (384, 168)


def test_night_dial_when_it_never_gets_fully_dark():
    tz = pytz.timezone(OSLO.timezone)
    night = sun_night(tz.localize(datetime(2026, 6, 21, 23, 30)), OSLO, tz)
    assert night["dark"] is None and night["light"] is None
    assert draw_night_dial(night, 384).size == (384, 168)


def test_moon_note_reads_naturally():
    tz = pytz.timezone(NEW_YORK.timezone)
    now = tz.localize(datetime(2026, 12, 9, 21, 30))
    night = sun_night(now, NEW_YORK, tz)
    # Two days after the new moon it set soon after the sun.
    assert moon_note(now, NEW_YORK, tz, until=night["sunrise"]) == "Down all night: good for stars"
    assert moon_note(tz.localize(datetime(2026, 12, 9, 13, 0)), NEW_YORK, tz).startswith("Up now, sets ")


def test_event_row_wraps_beside_its_date():
    row = draw_event_row(384, "DEC 21", "Winter solstice. Shortest day: 9h 15m of daylight.")
    assert row.width == 384 and row.height % 24 == 0
