"""Tests for the hob-protocol half of the virtual hood (no Home Assistant needed).

The command shapes below are copied from a Bosch NIT8660UC hob's real traffic, 2026-11-28.
"""

import asyncio
import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "custom_components" / "homeconnect_virtual_hood"))

import hood as hood_module  # noqa: E402
from hood import (  # noqa: E402
    OPTION_LIST,
    PROGRAM_AUTOMATIC,
    PROGRAM_GROUP,
    PROGRAM_VENTING,
    ROOT,
    SETTING_LIST,
    STATUS_LIST,
    UID_FAN_ACTIVE_PROGRAM,
    UID_LIGHTING,
    UID_OPERATION_STATE,
    UID_POWER_STATE,
    UID_VENTING_LEVEL,
    HoodCommand,
    HoodLink,
    VirtualHood,
)


def as_dict(values):
    return {v["uid"]: v["value"] for v in values}


def venting(level, intensive=0):
    return [{"uid": 256, "value": 55307}, {"uid": 55308, "value": level}, {"uid": 55305, "value": intensive}]


class TestDescription:
    def test_entries_carry_parents_and_no_values(self):
        desc = VirtualHood(3).description()
        assert all("value" not in d for d in desc)
        parents = {d["uid"]: d["parentUID"] for d in desc}
        assert parents[UID_POWER_STATE] == SETTING_LIST
        assert parents[UID_OPERATION_STATE] == STATUS_LIST
        assert parents[UID_VENTING_LEVEL] == OPTION_LIST
        assert parents[PROGRAM_VENTING] == PROGRAM_GROUP
        assert parents[PROGRAM_AUTOMATIC] == PROGRAM_GROUP
        # root entries need an explicit 0, or the hob withdraws the hood after 15 s
        assert parents[256] == ROOT
        assert parents[257] == ROOT

    def test_venting_level_max_is_fan_levels(self):
        desc = {d["uid"]: d for d in VirtualHood(3).description()}
        assert (desc[UID_VENTING_LEVEL]["min"], desc[UID_VENTING_LEVEL]["max"]) == (0, 3)
        assert desc[55305]["max"] == 0  # no boost levels: the hob scale stops at fan_levels

    def test_light_only_when_configured(self):
        assert UID_LIGHTING in {d["uid"] for d in VirtualHood(3).description()}
        assert UID_LIGHTING not in {d["uid"] for d in VirtualHood(3, has_light=False).description()}

    def test_rejects_impossible_levels(self):
        with pytest.raises(ValueError):
            VirtualHood(0)
        with pytest.raises(ValueError):
            VirtualHood(6)


class TestHobWrites:
    def test_venting_level(self):
        hood = VirtualHood(3)
        assert hood.apply_write(venting(2), automatic_level=2) == HoodCommand(fan_level=2)
        state = as_dict(hood.report_after_write(HoodCommand(fan_level=2)))
        assert state[UID_POWER_STATE] == 2
        assert state[UID_OPERATION_STATE] == 3
        assert state[UID_FAN_ACTIVE_PROGRAM] == PROGRAM_VENTING
        assert state[UID_VENTING_LEVEL] == 2

    def test_off_is_power_state_off(self):
        hood = VirtualHood(3)
        hood.apply_write(venting(3), automatic_level=2)
        assert hood.apply_write([{"uid": 539, "value": 1}], automatic_level=2) == HoodCommand(fan_level=0)
        state = as_dict(hood.report_after_write(HoodCommand(fan_level=0)))
        assert state[UID_POWER_STATE] == 1
        assert state[UID_OPERATION_STATE] == 0
        assert state[UID_FAN_ACTIVE_PROGRAM] == 0
        assert state[UID_VENTING_LEVEL] == 0

    def test_level_zero_is_off(self):
        assert VirtualHood(3).apply_write(venting(0), automatic_level=2).fan_level == 0

    def test_level_is_clamped(self):
        assert VirtualHood(3).apply_write(venting(5), automatic_level=2).fan_level == 3

    def test_boost_runs_top_speed(self):
        assert VirtualHood(3).apply_write(venting(0, intensive=2), automatic_level=2).fan_level == 3

    def test_automatic(self):
        cmd = VirtualHood(3).apply_write([{"uid": 256, "value": 55296}], automatic_level=2)
        assert cmd == HoodCommand(fan_level=2, automatic=True)

    def test_light(self):
        hood = VirtualHood(3)
        assert hood.apply_write([{"uid": 53253, "value": True}], automatic_level=2) == HoodCommand(light=True)
        assert hood.light is True
        assert as_dict(hood.values())[UID_LIGHTING] is True

    def test_light_ignored_without_light(self):
        assert VirtualHood(3, has_light=False).apply_write([{"uid": 53253, "value": True}], 2) is None

    def test_unrelated_write_is_ignored(self):
        assert VirtualHood(3).apply_write([{"uid": 4242, "value": 1}], automatic_level=2) is None


class TestSync:
    def test_fan_change_outside_hob_is_reported(self):
        hood = VirtualHood(3)
        state = as_dict(hood.sync(level=1))
        assert state[UID_POWER_STATE] == 2
        assert state[UID_VENTING_LEVEL] == 1
        assert as_dict(hood.values())[UID_OPERATION_STATE] == 3

    def test_no_change_reports_nothing(self):
        hood = VirtualHood(3)
        hood.sync(level=2, light=True)
        assert hood.sync(level=2, light=True) == []

    def test_mandatory_values_follow_state(self):
        hood = VirtualHood(3)
        hood.sync(level=0)
        assert as_dict(hood.values())[UID_POWER_STATE] == 1


class _FakeSession:
    """Stands in for the websocket session: each connect() takes the next outcome from a script."""

    script: list = []
    link: HoodLink | None = None

    def __init__(self, *args, **kwargs):
        pass

    async def connect(self):
        outcome = _FakeSession.script.pop(0)
        if not _FakeSession.script:
            _FakeSession.link._stopping = True
        if isinstance(outcome, BaseException):
            raise outcome
        # a working link that drops straight away
        _FakeSession.link._lost.set()

    async def close(self):
        pass


class TestHobLink:
    def run_link(self, monkeypatch, script):
        sleeps = []
        real_sleep = asyncio.sleep

        async def fake_sleep(delay):
            sleeps.append(delay)
            await real_sleep(0)

        monkeypatch.setattr(hood_module, "_HoodSession", _FakeSession)
        monkeypatch.setattr(hood_module.asyncio, "sleep", fake_sleep)
        link = HoodLink("hob.lan", "psk", "iv", VirtualHood(3), lambda _cmd: None, device_id="hood01")
        _FakeSession.link = link
        _FakeSession.script = list(script)
        asyncio.run(link.run())
        return sleeps

    def test_unreachable_warns_once_per_outage(self, monkeypatch, caplog):
        down = OSError("host unreachable")
        caplog.set_level(logging.DEBUG, logger=hood_module.__name__)
        sleeps = self.run_link(monkeypatch, [down, down, down, None, down, down, None])

        records = [(r.levelno, r.getMessage()) for r in caplog.records if "hob.lan" in r.getMessage()]
        unreachable = [lvl for lvl, msg in records if "not reachable" in msg]
        # startup outage: warn, then debug; after the link worked and dropped: warn again, then debug
        assert unreachable == [logging.WARNING, logging.DEBUG, logging.DEBUG, logging.WARNING, logging.DEBUG]
        back = [lvl for lvl, msg in records if "reachable again" in msg]
        assert back == [logging.INFO, logging.INFO]
        # backoff unchanged: doubles from 5 s, capped at 120 s
        assert sleeps == [5.0, 10.0, 20.0, 40.0, 80.0, 120.0]

    def test_first_connect_is_plain_info(self, monkeypatch, caplog):
        caplog.set_level(logging.DEBUG, logger=hood_module.__name__)
        self.run_link(monkeypatch, [None])
        levels = {r.levelno for r in caplog.records}
        assert logging.WARNING not in levels
        assert any("Connected to hob hob.lan" in r.getMessage() for r in caplog.records)
