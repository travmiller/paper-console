import copy
import os
import logging
import threading
import requests
import time
from collections import Counter
from datetime import datetime, timedelta
from typing import Dict, Any, Optional
from PIL import Image, ImageDraw

import app.config
from app.drivers.printer_mock import PrinterDriver
from app.config import current_date, current_datetime, format_time
from app.module_registry import register_module
from app import last_good
from app import preview as receipt_preview
from app.receipt_notices import print_as_of, print_offline
from app import receipt_draw as rd
from app.receipt import print_drawn, print_section, print_top

logger = logging.getLogger(__name__)
WEATHER_REQUEST_CONNECT_TIMEOUT_SECONDS = 5
WEATHER_REQUEST_READ_TIMEOUT_SECONDS = 20
WEATHER_REQUEST_TIMEOUT = (
    WEATHER_REQUEST_CONNECT_TIMEOUT_SECONDS,
    WEATHER_REQUEST_READ_TIMEOUT_SECONDS,
)
WEATHER_REQUEST_ATTEMPTS = 2
WEATHER_PREFETCH_READ_TIMEOUT_SECONDS = 60
WEATHER_PREFETCH_TIMEOUT = (
    WEATHER_REQUEST_CONNECT_TIMEOUT_SECONDS,
    WEATHER_PREFETCH_READ_TIMEOUT_SECONDS,
)
WEATHER_CACHE_MAX_AGE_SECONDS = 10 * 60
# Offline, print the last forecast for up to a day, marked with when it was fetched.
LAST_GOOD_MAX_AGE = timedelta(hours=24)
# From this hour on, the daily forecast starts with tomorrow.
EVENING_HOUR = 18
# Chances of rain below this print as blank, so the real ones stand out.
MIN_PRECIP_SHOWN = 10
# Receipt sections, each switched by a "show_<name>" setting (all on by default).
SECTIONS = ("current", "summary", "hourly", "daily")

_WEATHER_CACHE_LOCK = threading.Lock()
_WEATHER_CACHE: Dict[str, Dict[str, Any]] = {}


class WeatherFetchError(Exception):
    """Raised when fresh weather data cannot be fetched or validated."""


def _resolve_weather_request_config(
    config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Resolve weather request parameters from module and global config."""
    config = config or {}

    if config:
        location = config.get("location", {})
        latitude = (
            location.get("latitude")
            or config.get("latitude")
            or app.config.settings.latitude
        )
        longitude = (
            location.get("longitude")
            or config.get("longitude")
            or app.config.settings.longitude
        )
        timezone = (
            location.get("timezone")
            or config.get("timezone")
            or app.config.settings.timezone
        )
        city_name = (
            location.get("city_name")
            or config.get("city_name")
            or app.config.settings.city_name
        )
    else:
        latitude = app.config.settings.latitude
        longitude = app.config.settings.longitude
        timezone = app.config.settings.timezone
        city_name = app.config.settings.city_name

    temperature_unit = config.get("temperature_unit", "fahrenheit")
    if not temperature_unit:
        temperature_unit = "fahrenheit"
    return {
        "latitude": latitude,
        "longitude": longitude,
        "timezone": timezone,
        "city_name": city_name,
        "temperature_unit": temperature_unit,
    }


def _weather_cache_key(
    config: Optional[Dict[str, Any]] = None,
    module_id: Optional[str] = None,
) -> str:
    """Return a stable cache key for a weather module instance."""
    if module_id:
        return f"module:{module_id}"

    resolved = _resolve_weather_request_config(config)
    return (
        "weather:"
        f"{resolved['latitude']}:{resolved['longitude']}:"
        f"{resolved['timezone']}:{resolved['temperature_unit']}"
    )


def _evict_expired_weather_cache(now_monotonic: Optional[float] = None) -> None:
    """Drop stale weather cache entries once they exceed the TTL."""
    now_monotonic = now_monotonic or time.monotonic()
    with _WEATHER_CACHE_LOCK:
        expired_keys = [
            key
            for key, entry in _WEATHER_CACHE.items()
            if (now_monotonic - entry.get("stored_at_monotonic", 0.0))
            > WEATHER_CACHE_MAX_AGE_SECONDS
        ]
        for key in expired_keys:
            _WEATHER_CACHE.pop(key, None)


def clear_weather_cache() -> None:
    """Clear all cached weather data."""
    with _WEATHER_CACHE_LOCK:
        _WEATHER_CACHE.clear()


def _store_weather_cache(
    weather: Dict[str, Any],
    config: Optional[Dict[str, Any]] = None,
    module_id: Optional[str] = None,
) -> None:
    """Store a successful weather payload for later scheduled use."""
    if not weather.get("ok", True):
        return

    stored_at_monotonic = time.monotonic()
    stored_at_epoch = time.time()
    cache_key = _weather_cache_key(config, module_id)
    cached_weather = copy.deepcopy(weather)
    cached_weather["cache_key"] = cache_key
    cached_weather["fetched_at_epoch"] = stored_at_epoch

    with _WEATHER_CACHE_LOCK:
        _WEATHER_CACHE[cache_key] = {
            "weather": cached_weather,
            "stored_at_monotonic": stored_at_monotonic,
            "stored_at_epoch": stored_at_epoch,
        }


def get_cached_weather(
    config: Optional[Dict[str, Any]] = None,
    module_id: Optional[str] = None,
    max_age_seconds: int = WEATHER_CACHE_MAX_AGE_SECONDS,
) -> Optional[Dict[str, Any]]:
    """Return a fresh cached weather payload, or None if unavailable/stale."""
    now_monotonic = time.monotonic()
    _evict_expired_weather_cache(now_monotonic)

    cache_key = _weather_cache_key(config, module_id)
    with _WEATHER_CACHE_LOCK:
        entry = _WEATHER_CACHE.get(cache_key)
        if not entry:
            return None
        if (now_monotonic - entry.get("stored_at_monotonic", 0.0)) > max_age_seconds:
            _WEATHER_CACHE.pop(cache_key, None)
            return None
        return copy.deepcopy(entry.get("weather"))


def get_weather_condition(code: int) -> str:
    """Maps WMO Weather Codes to text per official WMO interpretation codes."""
    if code == 0:
        return "Clear"
    if code == 1:
        return "Mainly Clear"
    if code == 2:
        return "Partly Cloudy"
    if code == 3:
        return "Overcast"
    if code in [45, 48]:
        return "Fog"
    if code in [51, 53, 55]:
        return "Drizzle"
    if code in [56, 57]:
        return "Freezing Drizzle"
    if code in [61, 63, 65]:
        return "Rain"
    if code in [66, 67]:
        return "Freezing Rain"
    if code in [71, 73, 75]:
        return "Snow"
    if code == 77:
        return "Snow Grains"
    if code in [80, 81, 82]:
        return "Rain Showers"
    if code in [85, 86]:
        return "Snow Showers"
    if code == 95:
        return "Thunderstorm"
    if code in [96, 99]:
        return "Thunderstorm Hail"
    return "Unknown"


def _parse_hourly_forecast_datetime(value: Any) -> Optional[datetime]:
    """Parse Open-Meteo hourly timestamps into local datetimes."""
    if not isinstance(value, str) or not value:
        return None

    time_str_clean = value.split("+")[0].split("Z")[0]
    try:
        if len(time_str_clean) == 16:
            return datetime.strptime(time_str_clean, "%Y-%m-%dT%H:%M")
        if len(time_str_clean) >= 19:
            return datetime.strptime(time_str_clean[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return None
    return None


def _format_hourly_label(dt: datetime, anchor_hour: datetime) -> str:
    """Format one hourly forecast label using its explicit forecast hour."""
    return format_time(dt).replace(":00", "")


def _normalize_hourly_forecast_for_print(
    hourly_forecast: list,
    *,
    reference_time: Optional[datetime] = None,
) -> list:
    """Filter and relabel hourly forecast rows for the actual print time."""
    if not hourly_forecast:
        return []

    reference_time = reference_time or current_datetime()
    if getattr(reference_time, "tzinfo", None) is not None:
        reference_time = reference_time.replace(tzinfo=None)
    anchor_hour = reference_time.replace(minute=0, second=0, microsecond=0)
    normalized = []

    for hour_data in hourly_forecast:
        if not isinstance(hour_data, dict):
            continue

        dt = _parse_hourly_forecast_datetime(hour_data.get("hour_iso"))
        if dt is None:
            hour_value = hour_data.get("hour")
            if hour_value not in (None, ""):
                try:
                    dt = anchor_hour.replace(hour=int(hour_value), minute=0)
                    if dt < anchor_hour:
                        continue
                except (TypeError, ValueError):
                    dt = None

        if dt is not None and dt < anchor_hour:
            continue

        normalized_hour = copy.deepcopy(hour_data)
        if dt is not None:
            normalized_hour["time"] = _format_hourly_label(dt, anchor_hour)
            normalized_hour["hour"] = dt.strftime("%H")
            normalized_hour["hour_iso"] = dt.strftime("%Y-%m-%dT%H:%M")
        normalized.append(normalized_hour)

        if len(normalized) >= 24:
            break

    return normalized


def _last_good_key(config: Optional[Dict[str, Any]] = None) -> str:
    """Saved forecasts follow the location and unit, not the module instance."""
    resolved = _resolve_weather_request_config(config)
    return (
        f"weather_{resolved['latitude']}_{resolved['longitude']}_{resolved['temperature_unit']}"
    )


def _fetch_weather(
    config: Optional[Dict[str, Any]] = None,
    *,
    timeout=WEATHER_REQUEST_TIMEOUT,
    attempts: int = WEATHER_REQUEST_ATTEMPTS,
    module_id: Optional[str] = None,
):
    """Fetch weather from Open-Meteo with configurable timeout behavior."""
    resolved = _resolve_weather_request_config(config)
    latitude = resolved["latitude"]
    longitude = resolved["longitude"]
    timezone = resolved["timezone"]
    city_name = resolved["city_name"]
    temperature_unit = resolved["temperature_unit"]

    def _failure(reason: str, error: Optional[Exception] = None) -> Dict[str, Any]:
        return {
            "ok": False,
            "error": reason,
            "error_type": type(error).__name__ if error else None,
            "city": city_name,
            "forecast": [],
            "hourly_forecast": [],
            "temperature_unit": temperature_unit,
        }

    def _require_list(payload: Dict[str, Any], path: str, min_items: int = 1) -> list:
        value: Any = payload
        for part in path.split("."):
            if not isinstance(value, dict):
                raise WeatherFetchError(f"Weather response missing {path}")
            value = value.get(part)
        if not isinstance(value, list) or len(value) < min_items:
            raise WeatherFetchError(f"Weather response missing {path}")
        return value

    url = "https://api.open-meteo.com/v1/forecast"
    params = {
        "latitude": latitude,
        "longitude": longitude,
        "current_weather": "true",
        "daily": "weathercode,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        "hourly": "weathercode,temperature_2m,precipitation_probability,is_day",
        "timezone": timezone,
        "temperature_unit": temperature_unit,
        "forecast_days": 8,
        "forecast_hours": 24,
    }

    last_error: Optional[Exception] = None
    data = None
    for attempt in range(1, attempts + 1):
        started_at = time.monotonic()
        try:
            logger.info(
                "Weather request started: attempt=%s city=%s lat=%s lon=%s timezone=%s",
                attempt,
                city_name,
                latitude,
                longitude,
                timezone,
            )
            resp = requests.get(
                url,
                params=params,
                timeout=timeout,
            )
            status_code = getattr(resp, "status_code", None)
            raise_for_status = getattr(resp, "raise_for_status", None)
            if callable(raise_for_status):
                raise_for_status()
            data = resp.json()
            if not isinstance(data, dict):
                raise WeatherFetchError("Weather response was not a JSON object")
            if data.get("error"):
                reason = data.get("reason") or "Weather service returned an error"
                raise WeatherFetchError(str(reason))

            logger.info(
                "Weather request succeeded: attempt=%s status=%s elapsed_ms=%s city=%s",
                attempt,
                status_code,
                int((time.monotonic() - started_at) * 1000),
                city_name,
            )
            break
        except Exception as exc:
            last_error = exc
            logger.warning(
                "Weather request failed: attempt=%s elapsed_ms=%s city=%s error=%s",
                attempt,
                int((time.monotonic() - started_at) * 1000),
                city_name,
                exc,
            )
            if attempt < attempts and not receipt_preview.is_active():
                time.sleep(2)

    if data is None:
        reason = str(last_error) if last_error else "Weather request failed"
        return _failure(reason, last_error)

    try:
        current = data.get("current_weather")
        if not isinstance(current, dict):
            raise WeatherFetchError("Weather response missing current_weather")
        if current.get("temperature") is None:
            raise WeatherFetchError("Weather response missing current temperature")
        if current.get("weathercode") is None:
            raise WeatherFetchError("Weather response missing current weathercode")

        daily = data.get("daily", {})
        hourly = data.get("hourly", {})

        forecast = []
        daily_times = _require_list(data, "daily.time")
        daily_max = _require_list(data, "daily.temperature_2m_max")
        daily_min = _require_list(data, "daily.temperature_2m_min")
        daily_weathercode = _require_list(data, "daily.weathercode")
        daily_precip_prob = daily.get("precipitation_probability_max", [])

        today = current_date()

        for i in range(min(len(daily_times), 7)):
            try:
                dt = datetime.strptime(daily_times[i], "%Y-%m-%d")
                date_obj = dt.date()
                weather_code = daily_weathercode[i] if i < len(daily_weathercode) else 0
                condition = get_weather_condition(weather_code)
                high = int(daily_max[i]) if i < len(daily_max) else None
                low = int(daily_min[i]) if i < len(daily_min) else None
                precip_prob = (
                    int(daily_precip_prob[i])
                    if i < len(daily_precip_prob) and daily_precip_prob[i] is not None
                    else None
                )

                if date_obj == today:
                    day_label = "Today"
                    date_label = f"{dt.month}/{dt.day}"
                else:
                    day_label = dt.strftime("%a")
                    date_label = f"{dt.month}/{dt.day}"

                forecast.append(
                    {
                        "day": day_label,
                        "date": date_label,
                        "date_iso": date_obj.isoformat(),
                        "high": high,
                        "low": low,
                        "condition": condition,
                        "precipitation": precip_prob,
                    }
                )
            except (ValueError, IndexError, TypeError):
                continue

        if not forecast:
            raise WeatherFetchError("Weather response did not contain printable daily forecast rows")

        today_high = int(daily_max[0])
        today_low = int(daily_min[0])

        hourly_forecast = []
        current_time = current_datetime()
        if getattr(current_time, "tzinfo", None) is not None:
            current_time = current_time.replace(tzinfo=None)
        current_hour = current_time.replace(minute=0, second=0, microsecond=0)

        hourly_times = hourly.get("time", []) if isinstance(hourly, dict) else []
        hourly_codes = hourly.get("weathercode", []) if isinstance(hourly, dict) else []
        hourly_temps = hourly.get("temperature_2m", []) if isinstance(hourly, dict) else []
        hourly_precip_prob = (
            hourly.get("precipitation_probability", []) if isinstance(hourly, dict) else []
        )
        hourly_is_day = hourly.get("is_day", []) if isinstance(hourly, dict) else []

        for i in range(len(hourly_times)):
            dt = _parse_hourly_forecast_datetime(hourly_times[i])
            if dt is None:
                continue

            if dt < current_hour:
                continue

            weather_code = hourly_codes[i] if i < len(hourly_codes) else 0
            condition = get_weather_condition(weather_code)
            temp = int(hourly_temps[i]) if i < len(hourly_temps) else 0
            precip_prob = (
                int(hourly_precip_prob[i])
                if i < len(hourly_precip_prob) and hourly_precip_prob[i] is not None
                else None
            )

            hourly_forecast.append(
                {
                    "time": _format_hourly_label(dt, current_hour),
                    "hour": dt.strftime("%H"),
                    "hour_iso": dt.strftime("%Y-%m-%dT%H:%M"),
                    "temperature": temp,
                    "condition": condition,
                    "precipitation": precip_prob,
                    "is_day": bool(hourly_is_day[i]) if i < len(hourly_is_day) else True,
                }
            )

            if len(hourly_forecast) >= 24:
                break

        weather = {
            "ok": True,
            "current": int(current.get("temperature", 0)),
            "condition": get_weather_condition(current.get("weathercode", 0)),
            "is_day": bool(current.get("is_day", 1)),
            "high": today_high,
            "low": today_low,
            "city": city_name,
            "forecast": forecast,
            "hourly_forecast": hourly_forecast,
            "temperature_unit": temperature_unit,
        }
        _store_weather_cache(weather, config, module_id)
        last_good.save(_last_good_key(config), weather)
        return weather

    except Exception as exc:
        logger.warning("Weather response invalid: city=%s error=%s", city_name, exc)
        return _failure(str(exc), exc)


def prefetch_weather(
    config: Optional[Dict[str, Any]] = None,
    *,
    module_id: Optional[str] = None,
):
    """Warm weather data before a scheduled print using a longer timeout."""
    return _fetch_weather(
        config,
        timeout=WEATHER_PREFETCH_TIMEOUT,
        attempts=WEATHER_REQUEST_ATTEMPTS,
        module_id=module_id,
    )


def get_weather(config: Optional[Dict[str, Any]] = None, *, module_id: Optional[str] = None):
    """Fetch fresh weather data and cache successful results."""
    return _fetch_weather(
        config,
        timeout=WEATHER_REQUEST_TIMEOUT,
        attempts=WEATHER_REQUEST_ATTEMPTS,
        module_id=module_id,
    )


def _day_icon_type(condition: str) -> str:
    condition_lower = condition.lower()
    if (
        "thunderstorm" in condition_lower
        or "thunder" in condition_lower
        or "lightning" in condition_lower
    ):
        return "storm"
    elif "snow" in condition_lower:
        return "snowflake"
    elif (
        "rain" in condition_lower
        or "drizzle" in condition_lower
        or "showers" in condition_lower
    ):
        return "rain"
    elif condition_lower == "clear":
        return "sun"
    elif condition_lower in ["mainly clear", "partly cloudy"]:
        return "cloud-sun"
    elif condition_lower == "overcast":
        return "cloud"
    elif condition_lower == "fog" or "mist" in condition_lower:
        return "cloud-fog"
    else:
        return "cloud"


def _format_temperature(value: Any, units: str = '') -> str:
    """Format a temperature as "39°", or "39°F" when a unit is given."""
    if value in (None, "", "--"):
        return "--"

    try:
        temp_int = int(round(float(value)))
        units = str(units)
    except (TypeError, ValueError):
        return str(value)

    if units == '':
        return f"{temp_int}°"
    return f"{temp_int}°{units[0].upper()}"


def _describe_precipitation(condition: str) -> str:
    """Map forecast condition text to a simple precipitation label."""
    condition_lower = (condition or "").lower()
    if "thunder" in condition_lower:
        return "Storms"
    if "snow" in condition_lower:
        return "Snow"
    if "freezing" in condition_lower:
        return "Icy rain"
    if "rain" in condition_lower or "drizzle" in condition_lower or "showers" in condition_lower:
        return "Rain"
    return "Rain or snow"


def _build_24_hour_summary(weather: Dict[str, Any]) -> str:
    """One or two short sentences about the next 24 hours."""
    hourly = weather.get("hourly_forecast") or []
    if not hourly:
        return ""

    temps = []
    conditions = Counter()
    peak_precip = None
    peak_precip_hour = ""
    peak_precip_condition = ""

    for hour in hourly:
        temp = hour.get("temperature")
        if isinstance(temp, (int, float)):
            temps.append(int(round(temp)))

        condition = str(hour.get("condition") or "").strip()
        if condition and condition.lower() not in {"unknown", "unavailable"}:
            conditions[condition] += 1

        precip = hour.get("precipitation")
        if isinstance(precip, (int, float)):
            precip_int = int(round(precip))
            if peak_precip is None or precip_int > peak_precip:
                peak_precip = precip_int
                peak_precip_hour = str(hour.get("time") or "")
                peak_precip_condition = condition

    dominant_condition = ""
    if conditions:
        dominant_condition = conditions.most_common(1)[0][0].lower()
    elif weather.get("condition"):
        dominant_condition = str(weather.get("condition")).lower()

    if dominant_condition in {"clear", "mainly clear", "partly cloudy"}:
        parts = ["Fair"]
    elif dominant_condition:
        parts = [f"Mostly {dominant_condition}"]
    else:
        parts = ["Mixed"]

    if temps:
        parts.append(f"{_format_temperature(min(temps))} to {_format_temperature(max(temps))}")
        delta = temps[-1] - temps[0]
        if delta >= 4:
            parts.append("warming up")
        elif delta <= -4:
            parts.append("cooling off")
    sentence = ", ".join(parts) + "."

    if peak_precip is None or peak_precip < 20:
        return f"{sentence} Little chance of rain or snow."

    precip_type = _describe_precipitation(peak_precip_condition or dominant_condition)
    if peak_precip >= 60:
        chance = "likely"
    elif peak_precip >= 35:
        chance = "possible"
    else:
        chance = "a slight chance"
    when = f" around {peak_precip_hour}" if peak_precip_hour else ""
    return f"{sentence} {precip_type} {chance}{when} ({peak_precip}%)."


def _precip_text(precip: Any) -> str:
    """Only a real chance of rain gets a number, so it stands out."""
    if isinstance(precip, (int, float)) and precip >= MIN_PRECIP_SHOWN:
        return f"{int(precip)}%"
    return ""


def _daily_label(day_data: Dict[str, Any], today) -> str:
    """'Today' or a weekday, worked out at print time so saved forecasts stay right."""
    date_iso = day_data.get("date_iso")
    if date_iso:
        try:
            day = datetime.strptime(date_iso, "%Y-%m-%d").date()
        except ValueError:
            day = None
        if day is not None:
            return "Today" if day == today else day.strftime("%a")
    return str(day_data.get("day", "--"))


def visible_daily_forecast(forecast: list, now: datetime, days: int = 5) -> list:
    """The days to print: from today, or from tomorrow once it's evening."""
    today = now.date()
    rows = []
    for day_data in forecast:
        date_iso = day_data.get("date_iso")
        if date_iso:
            try:
                day = datetime.strptime(date_iso, "%Y-%m-%d").date()
            except ValueError:
                day = None
            if day is not None and (day < today or (day == today and now.hour >= EVENING_HOUR)):
                continue
        rows.append(day_data)
    return rows[:days]


CHART_LEFT = 14
CHART_TOP = 36
CHART_BOTTOM = 130
CHART_AXIS = 150
RAIN_TOP = 176
RAIN_BASE = 214
RAIN_MAX = 34

WEATHER_ICON_FILES = {"rain": "cloud-rain", "snow": "cloud-snow", "storm": "cloud-lightning"}


def _icon_file(icon_type: str) -> str:
    return WEATHER_ICON_FILES.get(icon_type, icon_type)


def draw_now_line(weather: Dict[str, Any], width: int) -> Image.Image:
    """'34° sunny now' on the left, the place on the right."""
    # The headline of the receipt: a size and weight step above the Medium summary below it.
    big = rd.font("bold", 28)
    body = rd.font("bold", 20)
    plain = rd.font("regular", 18)
    temp = _format_temperature(weather.get("current"))
    condition = str(weather.get("condition") or "").strip().lower()
    words = f" {condition} now" if condition else ""
    city = rd.clean(str(weather.get("city") or ""), plain)
    used = rd.width_of(temp, big) + rd.width_of(words, body)
    two_lines = city and used + rd.width_of(city, plain) + 12 > width
    image, draw = rd.canvas(width, 60 if two_lines else 34)
    rd.text(draw, (0, 28), temp, big, anchor="ls")
    rd.text(draw, (rd.width_of(temp, big), 28), words, body, anchor="ls")
    if city:
        rd.text(draw, (width, 54 if two_lines else 28), city, plain, anchor="rs")
    return image


def _hour_label(hour_data: Dict[str, Any]) -> str:
    """'6a', '12p' on 12-hour clocks; '06', '12' on 24-hour clocks."""
    try:
        hour = int(hour_data.get("hour"))
    except (TypeError, ValueError):
        return str(hour_data.get("time") or "").replace(" AM", "a").replace(" PM", "p")
    if app.config.settings.time_format == "24h":
        return f"{hour:02d}"
    return f"{hour % 12 or 12}{'a' if hour < 12 else 'p'}"


def draw_hourly_chart(hourly: list, width: int) -> Image.Image:
    """The next 24 hours: a temperature curve with every third hour marked and
    labelled, the hours along the bottom, then the chance of rain as bars."""
    hours = hourly[:24]
    temps = []
    for hour in hours:
        value = hour.get("temperature")
        temps.append(float(value) if isinstance(value, (int, float)) else None)
    known = [t for t in temps if t is not None]
    if not known:
        known = [0.0]
    low, high = min(known), max(known)
    spread = max(high - low, 1.0)
    count = len(hours)
    step = (width - 2 * CHART_LEFT) / max(1, count - 1)

    rain = [h.get("precipitation") if isinstance(h.get("precipitation"), (int, float)) else 0 for h in hours]
    has_rain = any(p >= MIN_PRECIP_SHOWN for p in rain)
    height = (RAIN_BASE + 2) if has_rain else (CHART_AXIS + 22)
    image, draw = rd.canvas(width, height)

    def xy(index: int):
        value = temps[index] if temps[index] is not None else low
        y = CHART_BOTTOM - (value - low) / spread * (CHART_BOTTOM - CHART_TOP)
        if high == low:
            y = (CHART_TOP + CHART_BOTTOM) / 2
        return (CHART_LEFT + index * step, y)

    points = [xy(i) for i in range(count)]
    # A light dot fill under the curve.
    fill = Image.new("1", (width, height), 1)
    fill_draw = ImageDraw.Draw(fill)
    fill_draw.polygon(points + [(points[-1][0], CHART_AXIS), (points[0][0], CHART_AXIS)], fill=0)
    fill_pixels = fill.load()
    pixels = image.load()
    for y in range(0, CHART_AXIS, 4):
        for x in range((y // 4) % 2 * 4, width, 8):
            if fill_pixels[x, y] == 0:
                for dx in (0, 1):
                    for dy in (0, 1):
                        if x + dx < width:
                            pixels[x + dx, y + dy] = 0
    rd.smooth_path(image, points, width=3)

    label_font = rd.font("bold", 15)
    hour_font = rd.font("medium", 15)
    for index in range(0, count, 3):
        x, y = points[index]
        draw.ellipse([x - 4, y - 4, x + 4, y + 4], fill=rd.WHITE, outline=rd.BLACK, width=2)
        if temps[index] is not None:
            label = _format_temperature(temps[index])
            half = rd.width_of(label, label_font) / 2
            lx = min(max(x, half), width - half)
            # Clear the curve on both sides of the point, not just the point.
            near = [points[j][1] for j in range(max(0, index - 1), min(count, index + 2))]
            rd.text(draw, (lx, min(near) - 10), label, label_font, anchor="ms")

    rd.rule(draw, 0, width, CHART_AXIS)
    labelled = []
    for index, hour in enumerate(hours):
        try:
            on_the_six = int(hour.get("hour")) % 6 == 0
        except (TypeError, ValueError):
            on_the_six = index % 6 == 0
        if index == 0 or (on_the_six and (not labelled or index - labelled[-1] >= 3)):
            labelled.append(index)
    if labelled and count - 1 - labelled[-1] >= 3:
        labelled.append(count - 1)
    for index in labelled:
        label = _hour_label(hours[index])
        half = rd.width_of(label, hour_font) / 2
        x = min(max(points[index][0], half), width - half)
        rd.text(draw, (x, CHART_AXIS + 18), label, hour_font, anchor="ms")

    if has_rain:
        rd.text(draw, (0, RAIN_TOP + 10), "RAIN", label_font, anchor="ls")
        rd.rule(draw, 0, width, RAIN_BASE)
        bar = max(4, int(step) - 3)
        for index, chance in enumerate(rain):
            if chance < 5:
                continue
            bar_height = max(3, int(round(chance / 100 * RAIN_MAX)))
            x0 = int(points[index][0] - bar / 2)
            top = RAIN_BASE - bar_height
            draw.rectangle([x0, top, x0 + bar - 1, RAIN_BASE - 1], outline=rd.BLACK, width=2)
            for yy in range(top + 2, RAIN_BASE - 2):
                for xx in range(x0 + 2, x0 + bar - 2):
                    if (xx + yy) % 4 < 2 and (xx // 2 + yy // 2) % 2 == 0:
                        pixels[xx, yy] = 0
    return image


def draw_daily_columns(daily: list, width: int, today) -> Image.Image:
    """Up to five days across: the day, an icon, the high in bold, the low, and the
    chance of rain when there's a real one."""
    days = daily[:5]
    column = width / max(1, len(days))
    name_font = rd.font("bold", 18)
    high_font = rd.font("bold", 18)
    low_font = rd.font("regular", 18)
    rain_font = rd.font("medium", 15)
    has_rain = any(_precip_text(day.get("precipitation")) for day in days)
    image, draw = rd.canvas(width, 112 + (20 if has_rain else 0))
    for index, day in enumerate(days):
        centre = int(column * index + column / 2)
        rd.text(draw, (centre, 18), _daily_label(day, today), name_font, anchor="ms")
        icon_type = _icon_file(_day_icon_type(str(day.get("condition") or "")))
        rd.paste_icon(image, icon_type, 30, centre - 15, 26)
        rd.text(draw, (centre, 80), _format_temperature(day.get("high")), high_font, anchor="ms")
        rd.text(draw, (centre, 104), _format_temperature(day.get("low")), low_font, anchor="ms")
        chance = _precip_text(day.get("precipitation"))
        if chance:
            text_width = rd.width_of(chance, rain_font)
            left = centre - (text_width + 16) // 2
            rd.paste_icon(image, "drop", 14, left, 112)
            rd.text(draw, (left + 16, 125), chance, rain_font, anchor="ls")
    return image


@register_module(
    type_id="weather",
    label="Weather",
    description="Current conditions and the forecast for the next hours and days",
    icon="cloud-sun",
    offline=False,
    category="content",
    config_schema={
        "type": "object",
        "description": "Current conditions and the forecast for the next hours and days.",
        "properties": {
            "location": {
                "type": "object",
                "title": "Location",
                "properties": {
                    "city_name": {"type": "string"},
                    "latitude": {"type": "number"},
                    "longitude": {"type": "number"},
                    "timezone": {"type": "string"},
                    "state": {"type": "string"},
                    "zipcode": {"type": "string"},
                },
                "required": ["city_name", "latitude", "longitude"],
            },
            "temperature_unit": {
                "type": "string",
                "title": "Temperature",
                "enum": ["fahrenheit", "celsius"],
                "enumNames": ["°F", "°C"],
                "default": "fahrenheit"
            },
            "show_current": {
                "type": "boolean",
                "title": "Current conditions",
                "description": "The temperature and sky right now",
                "default": True,
            },
            "show_summary": {
                "type": "boolean",
                "title": "24-hour summary",
                "description": "One sentence about the day ahead",
                "default": True,
            },
            "show_hourly": {
                "type": "boolean",
                "title": "24-hour chart",
                "description": "Temperature hour by hour, with the chance of rain",
                "default": True,
            },
            "show_daily": {
                "type": "boolean",
                "title": "5-day forecast",
                "description": "Highs, lows and rain. After 6 PM it starts tomorrow.",
                "default": True,
            },
        },
    },
    ui_schema={
        "location": {"ui:widget": "location"},
        "show_current": {"ui:checklist": "What prints"},
        "show_summary": {"ui:checklist": "What prints"},
        "show_hourly": {"ui:checklist": "What prints"},
        "show_daily": {"ui:checklist": "What prints"},
    },
)
def format_weather_receipt(
    printer: PrinterDriver,
    config: Dict[str, Any] = None,
    module_name: str = None,
    module_id: str = None,
    scheduled: bool = False,
):
    """Prints weather with current conditions plus compact hourly/daily forecasts."""
    if scheduled:
        weather = get_cached_weather(config, module_id=module_id)
        if not weather:
            resolved = _resolve_weather_request_config(config)
            weather = {
                "ok": False,
                "city": resolved["city_name"],
                "error": "No fresh prefetched weather data available.",
                "temperature_unit": resolved["temperature_unit"],
                "forecast": [],
                "hourly_forecast": [],
            }
    else:
        weather = get_weather(config, module_id=module_id)

    weather["hourly_forecast"] = _normalize_hourly_forecast_for_print(
        weather.get("hourly_forecast", []),
    )

    saved_at = None
    if not weather.get("ok", True):
        logger.warning(
            "Weather unavailable: city=%s error=%s", weather.get("city"), weather.get("error")
        )
        saved = last_good.load(_last_good_key(config), max_age=LAST_GOOD_MAX_AGE)
        if saved:
            weather, saved_at = saved
            weather["hourly_forecast"] = _normalize_hourly_forecast_for_print(
                weather.get("hourly_forecast", []),
            )

    config = config or {}
    show = {section: config.get(f"show_{section}", True) is not False for section in SECTIONS}

    print_top(printer, module_name or "WEATHER", icon="cloud-sun", saved_at=saved_at)

    if not weather.get("ok", True):
        print_offline(printer, "the weather service")
        return

    unit = weather.get("temperature_unit")

    if show["current"]:
        print_drawn(
            printer,
            lambda width: draw_now_line(weather, width),
            text=f"{_format_temperature(weather.get('current'), unit)} {weather.get('condition') or ''} · {weather.get('city') or ''}",
        )

    if show["summary"]:
        summary = _build_24_hour_summary(weather)
        if summary:
            printer.print_caption(summary)

    hourly_forecast = weather.get("hourly_forecast", [])
    if show["hourly"] and len(hourly_forecast) >= 2:
        print_section(printer, "Next 24 hours")
        print_drawn(printer, lambda width: draw_hourly_chart(hourly_forecast, width))

    daily = visible_daily_forecast(weather.get("forecast", []), current_datetime())
    if show["daily"] and daily:
        title = "Next 5 days" if _daily_label(daily[0], current_date()) != "Today" else "5-day forecast"
        print_section(printer, title)
        today = current_date()
        print_drawn(
            printer,
            lambda width: draw_daily_columns(daily, width, today),
            text="\n".join(
                f"{_daily_label(day, today)} {_format_temperature(day.get('high'))} {_format_temperature(day.get('low'))}"
                for day in daily
            ),
        )
