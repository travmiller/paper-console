from datetime import date, datetime, timedelta
import pytz
import math
from astral import LocationInfo
from astral.moon import elevation as moon_elevation, moonrise, moonset
from astral.sun import dawn, dusk, sun, zenith_and_azimuth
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
    """Today's sun: its path from sunrise to sunset, and whether it's up now."""
    s = sun(city.observer, date=now, tzinfo=tz)
    state = "day" if s["sunrise"] <= now < s["sunset"] else "night"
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
        "sunrise": s["sunrise"],
        "sunset": s["sunset"],
        "noon": s["noon"],
        "path": path,
        "now": now,
    }


def draw_sun_chart(day: Dict[str, Any], width: int) -> Image.Image:
    """The sun's arc over the horizon, sunrise at the left and sunset at the right.

    A ring marks the sun now: the arc is solid behind it and dashed ahead.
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
    columns = [
        (_short_time(day["sunrise"]), "sunrise", 0, "ls"),
        (_duration((day["sunset"] - day["sunrise"]).total_seconds()), "daylight", width // 2, "ms"),
        (_short_time(day["sunset"]), "sunset", width, "rs"),
    ]
    image, draw = rd.canvas(width, 52)
    for value, label, x, anchor in columns:
        rd.text(draw, (x, 24), value, big, anchor=anchor)
        rd.text(draw, (x, 46), label, small, anchor=anchor)
    return image


# --------------------------------------------------------------------------- night

def sun_night(now: datetime, city: LocationInfo, tz) -> Dict[str, Any]:
    """Tonight, from sunset to sunrise: when it gets fully dark and when it gets light.

    ``dark`` and ``light`` are None on summer nights far enough north that it never
    gets fully dark."""
    today = now.astimezone(tz).date()
    evening = today if now >= sun(city.observer, date=today, tzinfo=tz)["sunset"] else today - timedelta(days=1)
    morning = evening + timedelta(days=1)

    def twilight(event, day):
        try:
            return event(city.observer, date=day, depression=18, tzinfo=tz)
        except ValueError:
            return None

    dark, light = twilight(dusk, evening), twilight(dawn, morning)
    if dark is None or light is None:
        dark = light = None
    return {
        "now": now,
        "sunset": sun(city.observer, date=evening, tzinfo=tz)["sunset"],
        "sunrise": sun(city.observer, date=morning, tzinfo=tz)["sunrise"],
        "dark": dark,
        "light": light,
    }


NIGHT_DIAL_SIZE = 168
NIGHT_DIAL_RADIUS = 76


def _dial_angle(when: datetime) -> float:
    """Degrees for PIL: midnight at the bottom, noon at the top, clockwise."""
    return 90 + (when.hour + when.minute / 60) * 15


def _fill_sector(image: Image.Image, box, start: datetime, end: datetime, pattern: str) -> None:
    """Shade a slice of the dial: "lines" (night) prints as solid shade, "dots" (twilight) lighter."""
    a, b = _dial_angle(start), _dial_angle(end)
    if b <= a:
        b += 360
    mask = Image.new("1", image.size, 0)
    ImageDraw.Draw(mask).pieslice(box, a, b, fill=1)
    shade = Image.new("1", image.size, 1)
    draw = ImageDraw.Draw(shade)
    for y in range(0, image.height, 4):
        if pattern == "lines":
            draw.rectangle([0, y, image.width, y + 1], fill=0)
        else:
            for x in range((y // 4) % 2 * 2, image.width, 4):
                draw.rectangle([x, y, x + 1, y], fill=0)
    image.paste(shade, (0, 0), mask)


def draw_night_dial(night: Dict[str, Any], width: int) -> Image.Image:
    """A 24-hour dial with the night shaded and a hand at now; beside it the time
    until sunrise and when it gets dark and light."""
    size, radius = NIGHT_DIAL_SIZE, NIGHT_DIAL_RADIUS
    cx = cy = size // 2
    image, draw = rd.canvas(width, size)
    box = [cx - radius, cy - radius, cx + radius, cy + radius]
    sunset, sunrise, dark, light = night["sunset"], night["sunrise"], night["dark"], night["light"]
    if dark:
        _fill_sector(image, box, dark, light, "lines")
        _fill_sector(image, box, sunset, dark, "dots")
        _fill_sector(image, box, light, sunrise, "dots")
    else:
        _fill_sector(image, box, sunset, sunrise, "dots")
    draw.ellipse(box, outline=rd.BLACK, width=3)
    for hour in range(24):
        a = math.radians(90 + hour * 15)
        inner = radius - (9 if hour % 6 == 0 else 5)
        draw.line(
            [(cx + inner * math.cos(a), cy + inner * math.sin(a)), (cx + radius * math.cos(a), cy + radius * math.sin(a))],
            fill=rd.BLACK, width=2,
        )
    for when in (sunset, sunrise):  # small white suns on the rim
        a = math.radians(_dial_angle(when))
        x, y = cx + radius * math.cos(a), cy + radius * math.sin(a)
        draw.ellipse([x - 6, y - 6, x + 6, y + 6], fill=rd.WHITE, outline=rd.BLACK, width=2)
    a = math.radians(_dial_angle(night["now"]))
    tip = (cx + (radius - 14) * math.cos(a), cy + (radius - 14) * math.sin(a))
    draw.line([(cx, cy), tip], fill=rd.WHITE, width=10)  # a white edge keeps the hand clear of the shading
    draw.line([(cx, cy), tip], fill=rd.BLACK, width=4)
    draw.ellipse([cx - 5, cy - 5, cx + 5, cy + 5], fill=rd.BLACK)
    draw.ellipse([tip[0] - 6, tip[1] - 6, tip[0] + 6, tip[1] + 6], fill=rd.WHITE, outline=rd.BLACK, width=3)
    rd.text(draw, (cx, cy - radius + 24), "NOON", rd.font("bold", 13), anchor="ms", tracking=1)

    text_x = size + 14
    small, value_font = rd.font("regular", 18), rd.font("bold", 18)
    rd.text(draw, (text_x, 34), _duration((sunrise - night["now"]).total_seconds()), rd.font("bold", 30), anchor="ls")
    rd.text(draw, (text_x, 56), "until sunrise", small, anchor="ls")
    rows = [(dark, "dark"), (light, "first light"), (sunrise, "sunrise")] if dark else [(sunset, "sunset"), (sunrise, "sunrise")]
    y = 96
    for when, label in rows:
        rd.text(draw, (text_x, y), format_time(when), value_font, anchor="ls")
        rd.text(draw, (width, y), label, small, anchor="rs")
        y += 24
    if not dark:
        rd.text(draw, (text_x, y), "Never fully dark", small, anchor="ls")
    return image


def moon_note(now: datetime, city: LocationInfo, tz, until: datetime = None) -> str:
    """When the moon rises or sets next. ``until`` is sunrise at night, so a moon
    that stays down reads as a dark night for stars."""
    events = []
    start = now.astimezone(tz).date() - timedelta(days=1)
    for offset in range(3):
        day = start + timedelta(days=offset)
        for kind, find in (("rise", moonrise), ("set", moonset)):
            try:
                when = find(city.observer, day, tz)
            except ValueError:
                continue
            if when and when > now:
                events.append((when, kind))
    events.sort()
    if moon_elevation(city.observer, now.astimezone(pytz.utc)) > 0:
        sets = next((when for when, kind in events if kind == "set"), None)
        if sets is None or (until and sets > until):
            return "Up now, all night"
        return f"Up now, sets {format_time(sets)}"
    rises = next((when for when, kind in events if kind == "rise"), None)
    if rises is None or (until and rises > until):
        return "Down all night: good for stars"
    return f"Rises {format_time(rises)}"


# --------------------------------------------------------------------------- coming up

METEOR_SHOWERS = [  # (month, day of the peak night), name, meteors an hour at best
    ((1, 3), "Quadrantid", 80), ((4, 22), "Lyrid", 18), ((5, 6), "Eta Aquariid", 50),
    ((8, 12), "Perseid", 100), ((10, 21), "Orionid", 20), ((11, 17), "Leonid", 15),
    ((12, 13), "Geminid", 120),
]
FULL_MOON_NAMES = ["Wolf", "Snow", "Worm", "Pink", "Flower", "Strawberry", "Buck", "Sturgeon", "Harvest",
                   "Hunter's", "Beaver", "Cold"]
COMING_UP_DAYS = 75
COMING_UP_MAX = 4


def _sun_longitude(when: datetime) -> float:
    """The sun's ecliptic longitude in degrees, to about a hundredth of a degree."""
    n = (when - datetime(2000, 1, 1, 12, tzinfo=pytz.utc)).total_seconds() / 86400
    mean = 280.460 + 0.9856474 * n
    anomaly = math.radians(357.528 + 0.9856003 * n)
    return (mean + 1.915 * math.sin(anomaly) + 0.020 * math.sin(2 * anomaly)) % 360


def season_start(year: int, longitude: int) -> datetime:
    """The March equinox (0), June solstice (90), September equinox (180) or December solstice (270), in UTC."""
    month = {0: 3, 90: 6, 180: 9, 270: 12}[longitude]
    low = datetime(year, month, 16, tzinfo=pytz.utc)
    high = low + timedelta(days=10)

    def past(when):
        return ((_sun_longitude(when) - longitude + 180) % 360) - 180 >= 0

    while high - low > timedelta(minutes=10):
        middle = low + (high - low) / 2
        if past(middle):
            high = middle
        else:
            low = middle
    return high


def _daylight_text(city: LocationInfo, day: date, tz) -> str:
    try:
        s = sun(city.observer, date=day, tzinfo=tz)
    except ValueError:
        return ""
    return f" {rd.keep_together(_duration((s['sunset'] - s['sunrise']).total_seconds()))} of daylight."


def sky_events(now: datetime, city: LocationInfo, tz) -> List[Tuple[date, str]]:
    """Meteor showers, full moons, solstices and equinoxes in the next few weeks, soonest first."""
    today = now.astimezone(tz).date()
    last = today + timedelta(days=COMING_UP_DAYS)
    north = city.observer.latitude >= 0
    events = []
    for year in (today.year, today.year + 1):
        for (month, day), name, rate in METEOR_SHOWERS:
            peak = date(year, month, day)
            if not today <= peak <= last:
                continue
            lit = moon_info(tz.localize(datetime(year, month, day, 23)))["illumination"]
            sky = "dark sky" if lit < 35 else "moonlit, so fewer" if lit > 70 else "some moonlight"
            events.append((peak, f"{name} meteors peak: up to {rate} an hour, {sky}."))
        for longitude in (0, 90, 180, 270):
            day = season_start(year, longitude).astimezone(tz).date()
            if not today <= day <= last:
                continue
            if longitude in (0, 180):
                season = "Spring" if (longitude == 0) == north else "Autumn"
                events.append((day, f"{season} equinox. Day and night are about equal."))
            else:
                summer = (longitude == 90) == north
                kind = "Summer solstice. Longest day:" if summer else "Winter solstice. Shortest day:"
                events.append((day, kind + _daylight_text(city, day, tz)))
    k = moon_info(now)["lunation"]
    for step in range(4):
        full = _moon_event_utc(k + step + 0.5).astimezone(tz).date()
        if today <= full <= last:
            name = f"Full {FULL_MOON_NAMES[full.month - 1]} Moon." if north else "Full moon."
            events.append((full, name))
    return sorted(set(events))[:COMING_UP_MAX]


def draw_event_row(width: int, label: str, text: str) -> Image.Image:
    """A date in small bold capitals, the event beside it."""
    bold, body = rd.font("bold", 16), rd.font("medium", 18)
    lines = rd.wrap(rd.clean(text, body), body, width - 84)
    image, draw = rd.canvas(width, 24 * len(lines))
    rd.text(draw, (0, 18), label, bold, anchor="ls", tracking=1)
    for row, line in enumerate(lines):
        rd.text(draw, (84, 18 + row * 24), line, body, anchor="ls")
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
        (data.get("note", ""), body),
        (data["next_full_text"], plain),
    ]
    lines = [(value, fnt) for value, fnt in lines if value]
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
    description="The sun's path, sunrise and sunset, the moon and what's coming up in the sky",
    icon="moon-stars",
    offline=True,
    category="content",
    config_schema={
        "type": "object",
        "description": "The sun's path across the sky with sunrise and sunset (a night clock after dark), the moon tonight and this month's phases, then meteor showers, full moons and solstices coming up.",
        "properties": {
            "location": {
                "type": "null",
                "title": "Location",
            },
            "show_sun": {
                "type": "boolean",
                "title": "Sun",
                "description": "The sun's path, sunrise, daylight and sunset. After dark, a clock of the night instead",
                "default": True,
            },
            "show_moon": {
                "type": "boolean",
                "title": "Moon",
                "description": "Tonight's moon and this month's phases",
                "default": True,
            },
            "show_events": {
                "type": "boolean",
                "title": "Coming up",
                "description": "Meteor showers, full moons, solstices and equinoxes in the next few weeks",
                "default": True,
            },
        },
    },
    ui_schema={
        "location": {"ui:widget": "location", "ui:options": {"inheritOnly": True}},
        "show_sun": {"ui:checklist": "What prints"},
        "show_moon": {"ui:checklist": "What prints"},
        "show_events": {"ui:checklist": "What prints"},
    },
)
def format_astronomy_receipt(printer, config: Dict[str, Any] = None, module_name: str = None):
    """Print the sun's day (or a clock of the night after dark), the moon and what's coming up in the sky."""
    config = config or {}
    show_sun = config.get("show_sun", True) is not False
    show_moon = config.get("show_moon", True) is not False
    show_events = config.get("show_events", True) is not False

    tz = pytz.timezone(app.config.settings.timezone)
    now = app.config.current_datetime()
    if now.tzinfo is None:
        now = tz.localize(now)
    city = get_city_info()

    print_top(printer, module_name or "ASTRONOMY", icon="moon-stars")

    if not (show_sun or show_moon or show_events):
        print_notice(printer, "Nothing to show.", "Turn on Sun, Moon or Coming up in this module's settings.", icon="gear")
        return

    day = sun_day(now, city, tz)
    night = sun_night(now, city, tz) if day["state"] == "night" else None
    if show_sun and night:
        print_section(printer, "Tonight")
        print_drawn(
            printer,
            lambda width: draw_night_dial(night, width),
            space_after=10,
            text=f"Sunrise {format_time(night['sunrise'])}, in {_duration((night['sunrise'] - now).total_seconds())}",
        )
    elif show_sun:
        print_section(printer, "Sun")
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
            "note": moon_note(now, city, tz, until=night["sunrise"] if night else None),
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

    events = sky_events(now, city, tz) if show_events else []
    if events:
        print_section(printer, "Coming up")
        today = now.astimezone(tz).date()
        for when, text in events:
            label = "TODAY" if when == today else f"{when.strftime('%b').upper()} {when.day}"
            print_drawn(
                printer,
                lambda width, label=label, text=text: draw_event_row(width, label, text),
                space_after=8,
                text=f"{label} {text}",
            )
