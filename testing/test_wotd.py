"""Word of the Day: Merriam-Webster when online, bundled words otherwise."""

from datetime import date, timedelta
from unittest.mock import MagicMock

import requests

from app.modules import wotd


def _printed(printer):
    printed = [c.kwargs.get("text", "") for c in printer.print_block.call_args_list]
    printed += [c.args[0] for name in ("print_text", "print_bold", "print_body", "print_caption", "print_quote") for c in getattr(printer, name).call_args_list]
    return printed


def test_bundled_words_are_complete():
    words = wotd.load_words()
    assert len(words) >= 1000
    assert len({w["word"].lower() for w in words}) == len(words)
    for w in words:
        assert all(w.get(k) for k in ("word", "part_of_speech", "pronunciation", "definition", "example", "origin")), w
        assert len(w["origin"]) <= 110, w["word"]


def test_built_in_word_is_stable_for_a_day_and_changes_daily():
    day = date(2026, 12, 8)
    assert wotd.built_in_word(day) == wotd.built_in_word(day)
    assert wotd.built_in_word(day) != wotd.built_in_word(day + timedelta(days=1))
    days = {wotd.built_in_word(day + timedelta(days=n))["word"] for n in range(len(wotd.load_words()))}
    assert len(days) == len(wotd.load_words())  # every word gets a turn before any repeats


def test_falls_back_to_built_in_word_when_offline(monkeypatch):
    def offline(*args, **kwargs):
        raise requests.ConnectionError("no network")

    monkeypatch.setattr(wotd.requests, "get", offline)
    printer = MagicMock()
    wotd.format_text_receipt(printer, {})
    today = wotd.built_in_word(wotd.current_date())
    assert today["word"] in _printed(printer)
    assert today["definition"] in _printed(printer)
    assert today["origin"] in _printed(printer)


def test_uses_merriam_webster_when_online(monkeypatch):
    monkeypatch.setattr(wotd, "online_word", lambda: {"word": "petrichor", "definition": "rain smell"})
    printer = MagicMock()
    wotd.format_text_receipt(printer, {"source": "online"})
    assert "petrichor" in _printed(printer)


def test_built_in_only_never_touches_the_network(monkeypatch):
    monkeypatch.setattr(wotd.requests, "get", MagicMock(side_effect=AssertionError("network used")))
    printer = MagicMock()
    wotd.format_text_receipt(printer, {"source": "built_in"})
    assert wotd.built_in_word(wotd.current_date())["word"] in _printed(printer)


def test_online_word_borrows_a_built_in_origin(monkeypatch):
    monkeypatch.setattr(wotd, "online_word", lambda: {"word": "Petrichor", "definition": "rain smell"})
    printer = MagicMock()
    wotd.format_text_receipt(printer, {"source": "online"})
    origin = next(w["origin"] for w in wotd.load_words() if w["word"] == "petrichor")
    assert origin in _printed(printer)
