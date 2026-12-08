"""Integration tests for cron scheduling: scheduler loop, API endpoint, and
weather prefetch interplay."""

import asyncio
import types
from datetime import datetime

import pytest
import pytz
from fastapi import BackgroundTasks, HTTPException

import app.main as main_module
from app.config import (
    ChannelConfig,
    ChannelModuleAssignment,
    ModuleInstance,
    ScheduleRule,
)


def _run_one_scheduler_pass(monkeypatch, now, channels, modules=None, printed_modules=None):
    """Run scheduler_loop for exactly one evaluation pass."""
    triggered = []
    if printed_modules is None:
        printed_modules = []
    sleep_calls = {"count": 0}

    async def fake_sleep(_seconds):
        sleep_calls["count"] += 1
        if sleep_calls["count"] == 1:
            return None
        raise asyncio.CancelledError

    async def fake_trigger_channel(position, scheduled=False):
        triggered.append((position, scheduled))

    monkeypatch.setattr(main_module, "current_datetime", lambda: now)
    monkeypatch.setattr(main_module.asyncio, "sleep", fake_sleep)
    async def fake_print_module_direct(module_id, scheduled=False):
        printed_modules.append((module_id, scheduled))

    monkeypatch.setattr(main_module, "trigger_channel", fake_trigger_channel)
    monkeypatch.setattr(main_module, "print_module_direct", fake_print_module_direct)
    monkeypatch.setattr(main_module.settings, "channels", channels)
    monkeypatch.setattr(main_module.settings, "modules", modules or {})
    monkeypatch.setattr(main_module, "try_begin_print_job", lambda debounce=False: True)
    # Isolate from prefetch bookkeeping left behind by other tests.
    monkeypatch.setattr(main_module, "_weather_prefetch_state", {})

    try:
        asyncio.run(main_module.scheduler_loop())
    except asyncio.CancelledError:
        pass

    return triggered


class TestSchedulerLoop:
    def test_cron_rule_fires_at_matching_minute(self, monkeypatch):
        tz = pytz.timezone("America/New_York")
        now = tz.localize(datetime(2026, 6, 10, 22, 15, 5))
        channels = {
            3: ChannelConfig(
                modules=[],
                schedule_rules=[ScheduleRule(expression="15 22 * * *")],
            )
        }

        assert _run_one_scheduler_pass(monkeypatch, now, channels) == [(3, True)]

    def test_cron_rule_does_not_fire_off_minute(self, monkeypatch):
        now = datetime(2026, 6, 10, 22, 16, 0)
        channels = {
            3: ChannelConfig(
                modules=[],
                schedule_rules=[ScheduleRule(expression="15 22 * * *")],
            )
        }

        assert _run_one_scheduler_pass(monkeypatch, now, channels) == []

    def test_disabled_rule_is_skipped(self, monkeypatch):
        now = datetime(2026, 6, 10, 22, 15, 0)
        channels = {
            3: ChannelConfig(
                modules=[],
                schedule_rules=[ScheduleRule(expression="15 22 * * *", enabled=False)],
            )
        }

        assert _run_one_scheduler_pass(monkeypatch, now, channels) == []

    def test_overlapping_rules_print_once_per_channel(self, monkeypatch):
        # Wednesday 2026-06-10: both rules match the same minute.
        now = datetime(2026, 6, 10, 9, 0, 0)
        channels = {
            1: ChannelConfig(
                modules=[],
                schedule_rules=[
                    ScheduleRule(expression="0 9 * * *"),
                    ScheduleRule(expression="0 9 * * 1-5"),
                ],
            )
        }

        assert _run_one_scheduler_pass(monkeypatch, now, channels) == [(1, True)]

    def test_legacy_hhmm_schedule_still_fires(self, monkeypatch):
        now = datetime(2026, 4, 3, 12, 0)
        channels = {1: types.SimpleNamespace(schedule=["12:00"])}

        assert _run_one_scheduler_pass(monkeypatch, now, channels) == [(1, True)]

    def test_invalid_rule_does_not_break_other_channels(self, monkeypatch):
        now = datetime(2026, 6, 10, 9, 0, 0)
        channels = {
            1: types.SimpleNamespace(
                schedule=[],
                schedule_rules=[types.SimpleNamespace(expression="bad cron ! ! !", enabled=True)],
            ),
            2: ChannelConfig(
                modules=[],
                schedule_rules=[ScheduleRule(expression="0 9 * * *")],
            ),
        }

        assert _run_one_scheduler_pass(monkeypatch, now, channels) == [(2, True)]


class TestChannelScheduleRules:
    def test_prefers_cron_rules_over_legacy(self):
        channel = ChannelConfig(
            modules=[],
            schedule=["09:05"],
            schedule_rules=[ScheduleRule(expression="15 6 * * 1-5")],
        )

        rules = main_module._channel_schedule_rules(channel)
        assert [r.expression for r in rules] == ["15 6 * * 1-5"]

    def test_converts_legacy_schedule(self):
        channel = ChannelConfig(modules=[], schedule=["09:05", "18:30"])

        rules = main_module._channel_schedule_rules(channel)
        assert [r.expression for r in rules] == ["5 9 * * *", "30 18 * * *"]
        assert all(r.enabled for r in rules)

    def test_empty_channel(self):
        assert main_module._channel_schedule_rules(None) == []
        assert main_module._channel_schedule_rules(ChannelConfig(modules=[])) == []

    def test_enabled_expressions_skip_disabled(self):
        channel = ChannelConfig(
            modules=[],
            schedule_rules=[
                ScheduleRule(expression="0 9 * * *"),
                ScheduleRule(expression="0 17 * * *", enabled=False),
            ],
        )

        assert main_module._channel_enabled_expressions(channel) == ["0 9 * * *"]

    def test_preview_lines_respect_time_format(self, monkeypatch):
        channel = ChannelConfig(
            modules=[],
            schedule_rules=[
                ScheduleRule(expression="15 22 * * *"),
                ScheduleRule(expression="0 9 * * 1-5", enabled=False),
            ],
        )

        monkeypatch.setattr(main_module.settings, "time_format", "24h")
        lines = main_module._schedule_preview_lines(channel)
        assert lines == ["Every day at 22:15", "Weekdays at 09:00 (off)"]

        monkeypatch.setattr(main_module.settings, "time_format", "12h")
        lines = main_module._schedule_preview_lines(channel)
        assert lines[0] == "Every day at 10:15 PM"


class TestUpdateChannelScheduleEndpoint:
    def _call(self, monkeypatch, position, payload):
        monkeypatch.setattr(
            main_module.settings, "channels", {position: ChannelConfig(modules=[])}
        )

        async def fake_save(_snapshot):
            return None

        monkeypatch.setattr(main_module, "save_settings_background", fake_save)
        return asyncio.run(
            main_module.update_channel_schedule(position, BackgroundTasks(), payload)
        )

    def test_cron_payload_writes_typed_rules(self, monkeypatch):
        result = self._call(
            monkeypatch,
            3,
            {"rules": [{"expression": "30 8 * * 1-5", "enabled": True}]},
        )

        channel = main_module.settings.channels[3]
        assert channel.schedule_rules == [ScheduleRule(expression="30 8 * * 1-5")]
        assert channel.schedule == []
        assert result["schedule_preview"]

    def test_legacy_payload_is_converted(self, monkeypatch):
        self._call(monkeypatch, 3, ["18:30", "08:05"])

        channel = main_module.settings.channels[3]
        assert [r.expression for r in channel.schedule_rules] == [
            "5 8 * * *",
            "30 18 * * *",
        ]
        assert channel.schedule == []

    def test_invalid_cron_returns_400(self, monkeypatch):
        with pytest.raises(HTTPException) as exc_info:
            self._call(monkeypatch, 3, {"rules": [{"expression": "99 99 * * *"}]})
        assert exc_info.value.status_code == 400
        assert "Invalid cron expression" in exc_info.value.detail

    def test_invalid_legacy_time_returns_400(self, monkeypatch):
        with pytest.raises(HTTPException) as exc_info:
            self._call(monkeypatch, 3, ["25:99"])
        assert exc_info.value.status_code == 400

    def test_non_list_rules_returns_400(self, monkeypatch):
        with pytest.raises(HTTPException) as exc_info:
            self._call(monkeypatch, 3, {"rules": "0 9 * * *"})
        assert exc_info.value.status_code == 400

    def test_bad_payload_type_returns_400(self, monkeypatch):
        with pytest.raises(HTTPException) as exc_info:
            self._call(monkeypatch, 3, "0 9 * * *")
        assert exc_info.value.status_code == 400


class TestWeatherPrefetchWithCronRules:
    def _setup_channel(self, monkeypatch, schedule_rules):
        weather_module = ModuleInstance(id="weather-1", type="weather", name="Weather")
        channel = ChannelConfig(
            modules=[ChannelModuleAssignment(module_id="weather-1", order=0)],
            schedule_rules=schedule_rules,
        )

        monkeypatch.setattr(main_module.settings, "channels", {1: channel})
        monkeypatch.setattr(main_module.settings, "modules", {"weather-1": weather_module})
        monkeypatch.setattr(main_module, "_weather_prefetch_state", {})
        # Deterministic max lead so the prefetch window is open in tests.
        monkeypatch.setattr(
            main_module,
            "_weather_prefetch_lead_seconds",
            lambda module_id, scheduled_for: main_module.WEATHER_PREFETCH_MAX_LEAD_SECONDS,
        )

        prefetched = []

        async def fake_prefetch(module, scheduled_for, slot_key):
            prefetched.append((module.id, scheduled_for))

        monkeypatch.setattr(
            main_module, "_prefetch_weather_module_for_schedule", fake_prefetch
        )
        return prefetched

    def test_prefetch_warms_before_cron_fire(self, monkeypatch):
        prefetched = self._setup_channel(
            monkeypatch, [ScheduleRule(expression="30 8 * * *")]
        )
        now = datetime(2026, 6, 10, 8, 27, 0)

        async def run():
            await main_module._run_weather_prefetch_cycle(now)
            # Let the created prefetch task run.
            await asyncio.sleep(0)

        asyncio.run(run())

        assert prefetched == [("weather-1", datetime(2026, 6, 10, 8, 30))]

    def test_no_prefetch_when_fire_is_far_away(self, monkeypatch):
        prefetched = self._setup_channel(
            monkeypatch, [ScheduleRule(expression="0 18 * * *")]
        )
        now = datetime(2026, 6, 10, 8, 27, 0)

        asyncio.run(main_module._run_weather_prefetch_cycle(now))

        assert prefetched == []

    def test_no_prefetch_for_disabled_rule(self, monkeypatch):
        prefetched = self._setup_channel(
            monkeypatch, [ScheduleRule(expression="30 8 * * *", enabled=False)]
        )
        now = datetime(2026, 6, 10, 8, 27, 0)

        asyncio.run(main_module._run_weather_prefetch_cycle(now))

        assert prefetched == []


class TestModuleSchedules:
    def _module(self, module_id, *rules):
        return ModuleInstance(
            id=module_id,
            type="text",
            name=module_id,
            schedule_rules=[ScheduleRule(expression=r) for r in rules],
        )

    def test_unassigned_module_prints_on_its_own_schedule(self, monkeypatch):
        now = datetime(2026, 6, 10, 7, 45, 0)
        printed = []
        modules = {"m1": self._module("m1", "45 7 * * *")}

        triggered = _run_one_scheduler_pass(
            monkeypatch, now, {}, modules=modules, printed_modules=printed
        )

        assert triggered == []
        assert printed == [("m1", True)]

    def test_module_schedule_off_minute_does_not_print(self, monkeypatch):
        now = datetime(2026, 6, 10, 7, 46, 0)
        printed = []
        modules = {"m1": self._module("m1", "45 7 * * *")}

        _run_one_scheduler_pass(monkeypatch, now, {}, modules=modules, printed_modules=printed)

        assert printed == []

    def test_disabled_module_rule_is_skipped(self, monkeypatch):
        now = datetime(2026, 6, 10, 7, 45, 0)
        printed = []
        module = ModuleInstance(
            id="m1",
            type="text",
            schedule_rules=[ScheduleRule(expression="45 7 * * *", enabled=False)],
        )

        _run_one_scheduler_pass(
            monkeypatch, now, {}, modules={"m1": module}, printed_modules=printed
        )

        assert printed == []

    def test_module_not_reprinted_when_its_channel_printed_same_minute(self, monkeypatch):
        now = datetime(2026, 6, 10, 9, 0, 0)
        printed = []
        modules = {
            "in-channel": self._module("in-channel", "0 9 * * *"),
            "elsewhere": self._module("elsewhere", "0 9 * * *"),
        }
        channels = {
            2: ChannelConfig(
                modules=[ChannelModuleAssignment(module_id="in-channel", order=0)],
                schedule_rules=[ScheduleRule(expression="0 9 * * *")],
            )
        }

        triggered = _run_one_scheduler_pass(
            monkeypatch, now, channels, modules=modules, printed_modules=printed
        )

        assert triggered == [(2, True)]
        assert printed == [("elsewhere", True)]

    def test_assigned_module_prints_on_its_own_schedule(self, monkeypatch):
        now = datetime(2026, 6, 10, 12, 30, 0)
        printed = []
        modules = {"m1": self._module("m1", "30 12 * * *")}
        channels = {
            2: ChannelConfig(
                modules=[ChannelModuleAssignment(module_id="m1", order=0)],
                schedule_rules=[ScheduleRule(expression="0 9 * * *")],
            )
        }

        triggered = _run_one_scheduler_pass(
            monkeypatch, now, channels, modules=modules, printed_modules=printed
        )

        assert triggered == []
        assert printed == [("m1", True)]


class TestUpdateModuleScheduleEndpoint:
    def _setup(self, monkeypatch):
        module = ModuleInstance(id="m1", type="text", name="Note")
        monkeypatch.setattr(main_module.settings, "modules", {"m1": module})

        async def fake_save(_snapshot):
            return None

        monkeypatch.setattr(main_module, "save_settings_background", fake_save)
        return module

    def test_writes_normalized_rules(self, monkeypatch):
        self._setup(monkeypatch)
        result = asyncio.run(
            main_module.update_module_schedule(
                "m1",
                BackgroundTasks(),
                {"rules": [{"expression": "30 8 * * 1-5", "enabled": True}]},
            )
        )

        assert main_module.settings.modules["m1"].schedule_rules == [
            ScheduleRule(expression="30 8 * * 1-5")
        ]
        assert result["module"].id == "m1"

    def test_unknown_module_returns_404(self, monkeypatch):
        self._setup(monkeypatch)
        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(
                main_module.update_module_schedule("nope", BackgroundTasks(), {"rules": []})
            )
        assert exc_info.value.status_code == 404

    @pytest.mark.parametrize(
        "payload",
        [
            {"rules": [{"expression": "99 99 * * *"}]},
            {"rules": "0 9 * * *"},
            ["08:00"],
        ],
    )
    def test_bad_payload_returns_400(self, monkeypatch, payload):
        self._setup(monkeypatch)
        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(main_module.update_module_schedule("m1", BackgroundTasks(), payload))
        assert exc_info.value.status_code == 400

    def test_module_edit_keeps_existing_schedule(self, monkeypatch):
        module = self._setup(monkeypatch)
        module.schedule_rules = [ScheduleRule(expression="0 7 * * *")]
        monkeypatch.setattr(main_module.slack_manager, "reconcile", lambda: None)

        edited = ModuleInstance(id="m1", type="text", name="Renamed", schedule_rules=[])
        asyncio.run(main_module.update_module("m1", edited, BackgroundTasks()))

        saved = main_module.settings.modules["m1"]
        assert saved.name == "Renamed"
        assert saved.schedule_rules == [ScheduleRule(expression="0 7 * * *")]


class TestWeatherPrefetchForModuleSchedules:
    def test_unassigned_weather_module_is_prefetched(self, monkeypatch):
        weather_module = ModuleInstance(
            id="weather-solo",
            type="weather",
            schedule_rules=[ScheduleRule(expression="30 8 * * *")],
        )
        monkeypatch.setattr(main_module.settings, "channels", {})
        monkeypatch.setattr(main_module.settings, "modules", {"weather-solo": weather_module})
        monkeypatch.setattr(main_module, "_weather_prefetch_state", {})
        monkeypatch.setattr(
            main_module,
            "_weather_prefetch_lead_seconds",
            lambda module_id, scheduled_for: main_module.WEATHER_PREFETCH_MAX_LEAD_SECONDS,
        )
        prefetched = []

        async def fake_prefetch(module, scheduled_for, slot_key):
            prefetched.append((module.id, scheduled_for))

        monkeypatch.setattr(main_module, "_prefetch_weather_module_for_schedule", fake_prefetch)

        async def run():
            await main_module._run_weather_prefetch_cycle(datetime(2026, 6, 10, 8, 27, 0))
            await asyncio.sleep(0)

        asyncio.run(run())

        assert prefetched == [("weather-solo", datetime(2026, 6, 10, 8, 30))]
