"""On This Day data: every day of the year has light, printable events."""

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HISTORY = ROOT / "app" / "data" / "history"


def _builder():
    spec = importlib.util.spec_from_file_location("build_history", ROOT / "scripts" / "datasets" / "build_history.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _days():
    for path in sorted(HISTORY.glob("*.json")):
        for day, value in json.loads(path.read_text(encoding="utf-8")).items():
            yield f"{path.stem}-{day}", value["events"]


def test_every_day_of_the_year_has_events_and_highlights():
    days = dict(_days())
    assert len(days) == 366  # February 29 included
    for day, events in days.items():
        assert len(events) >= 5, day
        assert any(e.get("highlight") for e in events), day


def test_no_grim_events_slip_through():
    builder = _builder()
    grim = [(day, e["text"]) for day, events in _days() for e in events if builder.is_grim(e["text"])]
    assert grim == []
