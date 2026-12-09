from datetime import datetime, timedelta, timezone

from app import last_good
from app.receipt_notices import format_as_of

NOW = datetime(2026, 12, 8, 21, 30, tzinfo=timezone.utc)


def test_as_of_today_shows_only_the_time():
    saved = NOW.replace(hour=7, minute=5)
    assert format_as_of(saved, NOW).startswith("Offline · as of 7:05")


def test_as_of_yesterday_and_older():
    assert "as of yesterday" in format_as_of(NOW - timedelta(days=1), NOW)
    assert "as of Sat, Dec 5," in format_as_of(NOW - timedelta(days=3), NOW)


def test_last_good_round_trip_and_max_age():
    last_good.save("weather_1_2_f", {"temp": 61})
    data, saved_at = last_good.load("weather_1_2_f")
    assert data == {"temp": 61}
    assert saved_at.tzinfo is not None
    assert last_good.load("weather_1_2_f", max_age=timedelta(seconds=-1)) is None
    assert last_good.load("never_saved") is None
