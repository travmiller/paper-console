from datetime import datetime, timedelta
import pytz
import math
from astral import LocationInfo
from astral.sun import sun, zenith_and_azimuth
from typing import Dict, Any, List, Tuple
from PIL import Image, ImageDraw

import app.config
from app.config import format_time
from app.module_registry import register_module
from app import receipt_draw as rd
from app.receipt import print_drawn, print_section, print_top
from app.receipt_notices import print_notice

# Dynamic Location from Config
def get_city_info():
    return LocationInfo(
        app.config.settings.city_name, 
        "Local", 
        app.config.settings.timezone, 
        app.config.settings.latitude, 
        app.config.settings.longitude
    )

SYNODIC_MONTH = 29.530588861
# Minutes between sun positions on the sun path chart.
SUN_PATH_STEP_MINUTES = 5


def _moon_event_utc(k: float) -> datetime:
    """UTC time of the new (whole k) or full (k + 0.5) moon number k after Jan 2000.

    Meeus, Astronomical Algorithms, ch. 49, with the larger periodic terms: within a
    few minutes, plenty for printing the date.
    """
    t = k / 1236.85
    jde = (
        2451550.09766 + SYNODIC_MONTH * k + 0.00015437 * t * t
        - 0.000000150 * t ** 3 + 0.00000000073 * t ** 4
    )
    e = 1 - 0.002516 * t - 0.0000074 * t * t
    m = math.radians(2.5534 + 29.10535670 * k - 0.0000014 * t * t)
    mp = math.radians(201.5643 + 385.81693528 * k + 0.0107582 * t * t + 0.00001238 * t ** 3)
    f = math.radians(160.7108 + 390.67050284 * k - 0.0016118 * t * t - 0.00000227 * t ** 3)
    om = math.radians(124.7746 - 1.56375588 * k + 0.0020672 * t * t)
    if k % 1 == 0:  # new moon
        terms = (
            -0.40720 * math.sin(mp) + 0.17241 * e * math.sin(m) + 0.01608 * math.sin(2 * mp)
            + 0.01039 * math.sin(2 * f) + 0.00739 * e * math.sin(mp - m)
            - 0.00514 * e * math.sin(mp + m) + 0.00208 * e * e * math.sin(2 * m)
            - 0.00111 * math.sin(mp - 2 * f) - 0.00057 * math.sin(mp + 2 * f)
            + 0.00056 * e * math.sin(2 * mp + m) - 0.00042 * math.sin(3 * mp)
            + 0.00042 * e * math.sin(m + 2 * f) + 0.00038 * e * math.sin(m - 2 * f)
            - 0.00024 * e * math.sin(2 * mp - m) - 0.00017 * math.sin(om)
        )
    else:  # full moon
        terms = (
            -0.40614 * math.sin(mp) + 0.17302 * e * math.sin(m) + 0.01614 * math.sin(2 * mp)
            + 0.01043 * math.sin(2 * f) + 0.00734 * e * math.sin(mp - m)
            - 0.00515 * e * math.sin(mp + m) + 0.00209 * e * e * math.sin(2 * m)
            - 0.00111 * math.sin(mp - 2 * f) - 0.00057 * math.sin(mp + 2 * f)
            + 0.00056 * e * math.sin(2 * mp + m) - 0.00042 * math.sin(3 * mp)
            + 0.00042 * e * math.sin(m + 2 * f) + 0.00038 * e * math.sin(m - 2 * f)
            - 0.00024 * e * math.sin(2 * mp - m) - 0.00017 * math.sin(om)
        )
    jde += terms
    return datetime(2000, 1, 1, 12, tzinfo=pytz.utc) + timedelta(days=jde - 2451545.0)


def _quarter_utc(k: float) -> datetime:
    """UTC time of the first (k + 0.25) or last (k + 0.75) quarter moon number k.

    Meeus, Astronomical Algorithms, ch. 49, quarter-phase terms: within minutes."""
    t = k / 1236.85
    jde = (
        2451550.09766 + SYNODIC_MONTH * k + 0.00015437 * t * t
        - 0.000000150 * t ** 3 + 0.00000000073 * t ** 4
    )
    e = 1 - 0.002516 * t - 0.0000074 * t * t
    m = math.radians(2.5534 + 29.10535670 * k - 0.0000014 * t * t)
    mp = math.radians(201.5643 + 385.81693528 * k + 0.0107582 * t * t + 0.00001238 * t ** 3)
    f = math.radians(160.7108 + 390.67050284 * k - 0.0016118 * t * t - 0.00000227 * t ** 3)
    om = math.radians(124.7746 - 1.56375588 * k + 0.0020672 * t * t)
    terms = (
        -0.62801 * math.sin(mp) + 0.17172 * e * math.sin(m) - 0.01183 * e * math.sin(mp + m)
        + 0.00862 * math.sin(2 * mp) + 0.00804 * math.sin(2 * f) + 0.00454 * e * math.sin(mp - m)
        + 0.00204 * e * e * math.sin(2 * m) - 0.00180 * math.sin(mp - 2 * f)
        - 0.00070 * math.sin(mp + 2 * f) - 0.00040 * math.sin(3 * mp)
        - 0.00034 * e * math.sin(2 * mp - m) + 0.00032 * e * math.sin(m + 2 * f)
        + 0.00032 * e * math.sin(m - 2 * f) - 0.00028 * e * e * math.sin(mp + 2 * m)
        + 0.00027 * e * math.sin(2 * mp + m) - 0.00017 * math.sin(om)
    )
    w = (
        0.00306 - 0.00038 * e * math.cos(m) + 0.00026 * math.cos(mp)
        - 0.00002 * math.cos(mp - m) + 0.00002 * math.cos(mp + m) + 0.00002 * math.cos(2 * f)
    )
    jde += terms + (w if (k % 1) < 0.5 else -w)
    return datetime(2000, 1, 1, 12, tzinfo=pytz.utc) + timedelta(days=jde - 2451545.0)


def lunation_phases(k: int, tz) -> List[Tuple[str, datetime]]:
    """The four main phases of moon cycle number ``k``, from its new moon."""
    return [
        ("New", _moon_event_utc(k).astimezone(tz)),
        ("First qtr", _quarter_utc(k + 0.25).astimezone(tz)),
        ("Full", _moon_event_utc(k + 0.5).astimezone(tz)),
        ("Last qtr", _quarter_utc(k + 0.75).astimezone(tz)),
    ]


def moon_info(now: datetime) -> Dict[str, Any]:
    """The moon's age and the last new, next new and next full moon around ``now``."""
    now_utc = now.astimezone(pytz.utc)
    years = (now_utc - datetime(2000, 1, 1, tzinfo=pytz.utc)).days / 365.25
    k = math.floor(years * 12.3685) - 2
    last_new = _moon_event_utc(k)
    while _moon_event_utc(k + 1) <= now_utc:
        k += 1
        last_new = _moon_event_utc(k)
    next_new = _moon_event_utc(k + 1)
    full = _moon_event_utc(k + 0.5)
    next_full = full if full > now_utc else _moon_event_utc(k + 1.5)
    age_days = (now_utc - last_new).total_seconds() / 86400
    fraction = age_days / ((next_new - last_new).total_seconds() / 86400)
    return {
        "fraction": fraction,
        "illumination": int(round((1 - math.cos(2 * math.pi * fraction)) / 2 * 100)),
        "next_new": next_new.astimezone(now.tzinfo),
        "next_full": next_full.astimezone(now.tzinfo),
        "lunation": k,
    }


def get_moon_phase_text(fraction: float) -> str:
    """Phase name for the moon's age as a fraction of the cycle (0 = new, 0.5 = full).

    The four main phases get about a day either side; the rest are crescents and gibbous.
    """
    window = 1 / SYNODIC_MONTH
    for center, name in ((0.0, "New Moon"), (0.25, "First Quarter"), (0.5, "Full Moon"), (0.75, "Last Quarter"), (1.0, "New Moon")):
        if abs(fraction - center) <= window:
            return name
    if fraction < 0.25:
        return "Waxing Crescent"
    if fraction < 0.5:
        return "Waxing Gibbous"
    if fraction < 0.75:
        return "Waning Gibbous"
    return "Waning Crescent"


MOON_HATCH_PITCH = 4  # the shadow is 2-dot lines every 4 rows: reads as shade, prints solid


def draw_moon_phase_image(phase: float, size: int) -> Image.Image:
    """Draw the moon's phase: a 2-dot outline, the lit part white and the shadow
    in horizontal hatching. Thermal paper prints solid lines reliably, where a
    grey dither comes out faint and speckled."""
    image = Image.new("1", (size, size), 1)
    pixels = image.load()

    center_x = size // 2
    center_y = size // 2
    radius = max(2, (size // 2) - 2)

    cycle = (phase % 28) / 28.0
    phase_angle = abs(cycle * 2 * math.pi - math.pi)
    # Waxing moon is lit on the right; waning moon is lit on the left.
    sun_x = math.sin(phase_angle) * (1 if cycle < 0.5 else -1)
    sun_z = math.cos(phase_angle)

    for py in range(center_y - radius, center_y + radius + 1):
        if (py - center_y) % MOON_HATCH_PITCH >= 2:
            continue
        ny = (py - center_y) / radius
        for px in range(center_x - radius, center_x + radius + 1):
            nx = (px - center_x) / radius
            nz_sq = 1 - nx * nx - ny * ny
            if nz_sq < 0:
                continue
            if nx * sun_x + math.sqrt(nz_sq) * sun_z <= 0:
                pixels[px, py] = 0

    draw = ImageDraw.Draw(image)
    draw.ellipse(
        [center_x - radius - 1, center_y - radius - 1, center_x + radius + 1, center_y + radius + 1],
        outline=0,
        width=2,
    )
    return image


_draw_smooth_path = rd.smooth_path


SUN_CHART_HEIGHT = 84
SUN_HORIZON_Y = 70
SUN_ARC_LEFT = 20


def _short_time(when: datetime) -> str:
    """'7:08' for 12-hour clocks (the column says sunrise or sunset), '16:28' for 24-hour."""
    return format_time(when).split(" ")[0]


def _duration(seconds: float) -> str:
    minutes = max(0, int(round(seconds / 60)))
    return f"{minutes // 60}h {minutes % 60:02d}m"


def sun_day(now: datetime, city: LocationInfo, tz) -> Dict[str, Any]:
    """The day the Sun section shows: today until sunset, then tomorrow."""
    today = sun(city.observer, date=now, tzinfo=tz)
    state = "day"
    s = today
    if now >= today["sunset"]:
        state = "night"
        s = sun(city.observer, date=now + timedelta(days=1), tzinfo=tz)
    elif now < today["sunrise"]:
        state = "night"
    path = []
    current = s["sunrise"]
    while current <= s["sunset"]:
        zenith, _ = zenith_and_azimuth(city.observer, current, with_refraction=True)
        path.append((current, 90.0 - zenith))
        current += timedelta(minutes=SUN_PATH_STEP_MINUTES)
    zenith, _ = zenith_and_azimuth(city.observer, s["sunset"], with_refraction=True)
    path.append((s["sunset"], 90.0 - zenith))
    return {
        "state": state,
        "tomorrow": s is not today,
        "sunrise": s["sunrise"],
        "sunset": s["sunset"],
        "noon": s["noon"],
        "path": path,
        "now": now,
    }


def draw_sun_chart(day: Dict[str, Any], width: int) -> Image.Image:
    """The sun's arc over the horizon, sunrise at the left and sunset at the right.

    By day a ring marks the sun now: the arc is solid behind it and dashed ahead.
    At night the whole arc is dashed, with a small arrow where the sun will rise.
    """
    image, draw = rd.canvas(width, SUN_CHART_HEIGHT)
    horizon = SUN_HORIZON_Y
    left, right = SUN_ARC_LEFT, width - SUN_ARC_LEFT
    rd.rule(draw, 0, width, horizon)
    for row in range(horizon + 4, SUN_CHART_HEIGHT, 4):
        rd.dotted_line(draw, (row // 4) % 2 * 3, width, row, dot=2, gap=4)

    start, end = day["sunrise"], day["sunset"]
    span = max(1.0, (end - start).total_seconds())
    peak = max((alt for _, alt in day["path"]), default=1.0) or 1.0

    def point(when, altitude):
        x = left + (right - left) * (when - start).total_seconds() / span
        y = horizon - max(0.0, altitude) / peak * (horizon - 18)
        return (x, y)

    points = [point(when, alt) for when, alt in day["path"]]
    now = day["now"]
    if day["state"] == "day":
        done = [p for (when, _), p in zip(day["path"], points) if when <= now]
        ahead = [p for (when, _), p in zip(day["path"], points) if when > now]
        here = point(now, _altitude_at(day, now))
        _draw_smooth_path(image, [here] + ahead, width=2, dash=(4, 4))
        _draw_smooth_path(image, done + [here], width=3)
        x, y = here
        draw.ellipse([x - 7, y - 7, x + 7, y + 7], fill=rd.WHITE, outline=rd.BLACK, width=3)
        label_font = rd.font("bold", 15)
        label_x = min(max(0, x - 15), width - rd.width_of("NOW", label_font))
        # Under the ring when the sun is high, so it stays clear of the noon label.
        label_y = y + 24 if y < 40 else y - 14
        rd.text(draw, (label_x, label_y), "NOW", label_font, anchor="ls")
    else:
        _draw_smooth_path(image, points, width=2, dash=(4, 4))
        x = left
        draw.line([(x - 6, horizon - 6), (x, horizon - 12), (x + 6, horizon - 6)], fill=rd.BLACK, width=3)

    noon_font = rd.font("medium", 15)
    rd.text(draw, (width // 2, 12), f"noon {_short_time(day['noon'])}", noon_font, anchor="ms")
    return image


def _altitude_at(day: Dict[str, Any], when: datetime) -> float:
    path = day["path"]
    for (t0, a0), (t1, a1) in zip(path, path[1:]):
        if t0 <= when <= t1:
            share = (when - t0).total_seconds() / max(1.0, (t1 - t0).total_seconds())
            return a0 + (a1 - a0) * share
    return 0.0


def draw_sun_times(day: Dict[str, Any], width: int) -> Image.Image:
    """Sunrise, day length and sunset in three columns, big times over small labels."""
    big = rd.font("bold", 24)
    small = rd.font("regular", 18)
    note = rd.font("bold", 15)
    columns = [
        (_short_time(day["sunrise"]), "sunrise", 0, "ls"),
        (_duration((day["sunset"] - day["sunrise"]).total_seconds()), "daylight", width // 2, "ms"),
        (_short_time(day["sunset"]), "sunset", width, "rs"),
    ]
    until = ""
    if day["state"] == "night":
        until = f"in {_duration((day['sunrise'] - day['now']).total_seconds())}"
    image, draw = rd.canvas(width, 52 + (20 if until else 0))
    for value, label, x, anchor in columns:
        rd.text(draw, (x, 24), value, big, anchor=anchor)
        rd.text(draw, (x, 46), label, small, anchor=anchor)
    if until:
        rd.text(draw, (0, 66), until, note, anchor="ls")
    return image


def draw_moon_today(data: Dict[str, Any], width: int) -> Image.Image:
    """Tonight's moon on the left; its phase, how much is lit and the next full moon."""
    size = 76
    moon = draw_moon_phase_image(data["fraction"] * 28, size=size)
    bold = rd.font("bold", 18)
    body = rd.font("medium", 18)
    plain = rd.font("regular", 18)
    lines = [
        (data["phase"].capitalize(), bold),
        (f"{data['illumination']}% lit, {'growing' if data['fraction'] < 0.5 else 'shrinking'}", body),
        (data["next_full_text"], plain),
    ]
    text_x = size + 16
    wrapped = []
    for value, fnt in lines:
        wrapped += [(line, fnt) for line in rd.wrap(value, fnt, width - text_x)]
    height = max(size, len(wrapped) * 24)
    image, draw = rd.canvas(width, height)
    image.paste(moon, (0, (height - size) // 2))
    y = (height - len(wrapped) * 24) // 2
    for line, fnt in wrapped:
        rd.text(draw, (text_x, y + 18), line, fnt, anchor="ls")
        y += 24
    return image


def draw_moon_phases(phases: List[Tuple[str, datetime]], width: int) -> Image.Image:
    """The cycle's four main phases in a row: a small moon, the date, the phase."""
    date_font = rd.font("bold", 18)
    label_font = rd.font("regular", 15)
    column = width // 4
    image, draw = rd.canvas(width, 76)
    for index, (label, when) in enumerate(phases):
        centre = column * index + column // 2
        moon = draw_moon_phase_image(index * 7, size=32)
        image.paste(moon, (centre - 16, 0))
        rd.text(draw, (centre, 54), f"{when.strftime('%b')} {when.day}", date_font, anchor="ms")
        rd.text(draw, (centre, 72), label, label_font, anchor="ms")
    return image


@register_module(
    type_id="astronomy",
    label="Astronomy",
    description="The sun's path, sunrise and sunset, and the moon",
    icon="moon-stars",
    offline=True,
    category="content",
    config_schema={
        "type": "object",
        "description": "The sun's path across the sky with sunrise and sunset, then the moon tonight and this month's phases. Uses the location in General Settings.",
        "properties": {
            "show_sun": {
                "type": "boolean",
                "title": "Sun",
                "description": "The sun's path, sunrise, daylight and sunset.",
                "default": True,
            },
            "show_moon": {
                "type": "boolean",
                "title": "Moon",
                "description": "Tonight's moon and this month's phases.",
                "default": True,
            },
        },
    },
)
def format_astronomy_receipt(printer, config: Dict[str, Any] = None, module_name: str = None):
    """Print the sun's day and the moon."""
    config = config or {}
    show_sun = config.get("show_sun", True) is not False
    show_moon = config.get("show_moon", True) is not False

    tz = pytz.timezone(app.config.settings.timezone)
    now = app.config.current_datetime()
    if now.tzinfo is None:
        now = tz.localize(now)
    city = get_city_info()

    print_top(printer, module_name or "ASTRONOMY", icon="moon-stars")

    if not show_sun and not show_moon:
        print_notice(printer, "Nothing to show.", "Turn on Sun or Moon in this module's settings.", icon="gear")
        return

    if show_sun:
        day = sun_day(now, city, tz)
        print_section(printer, "Sun tomorrow" if day["tomorrow"] else "Sun")
        print_drawn(printer, lambda width: draw_sun_chart(day, width), space_after=6)
        print_drawn(
            printer,
            lambda width: draw_sun_times(day, width),
            text=f"Sunrise {format_time(day['sunrise'])} · Sunset {format_time(day['sunset'])}",
        )

    if show_moon:
        moon = moon_info(now)
        days_to_full = (moon["next_full"].date() - now.date()).days
        if days_to_full == 0:
            next_full = "Full moon tonight"
        elif days_to_full == 1:
            next_full = "Full moon tomorrow"
        else:
            next_full = f"Full moon in {days_to_full} days"
        moon_today = {
            "fraction": moon["fraction"],
            "phase": get_moon_phase_text(moon["fraction"]),
            "illumination": moon["illumination"],
            "next_full_text": next_full,
        }
        phases = lunation_phases(moon["lunation"], now.tzinfo)
        print_section(printer, "Moon")
        print_drawn(
            printer,
            lambda width: draw_moon_today(moon_today, width),
            space_after=12,
            text=f"{moon_today['phase']}, {moon_today['illumination']}% lit. {next_full}",
        )
        print_drawn(printer, lambda width: draw_moon_phases(phases, width))
