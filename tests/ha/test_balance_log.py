"""How long balancing the cells takes (as of 2026.12.45) - balance_log.py."""
import json
from datetime import timedelta

import pytest
from homeassistant.util import dt as dt_util

from custom_components.ess_manager.balance_log import KEEP, BalanceLog
from custom_components.ess_manager.diagnostics import async_get_config_entry_diagnostics

from .conftest import base_states
from .test_night_battery import _entry

T, M = 1_800_000_000, 60


def run(log, rows, start=T, target=55.2):
    """[(minutes, SOC, V, mV, holding)]: a cycle every minute."""
    at = start
    for minutes, soc, volts, mv, holding in rows:
        for i in range(minutes):
            log.step(at, soc, volts, mv(i) if callable(mv) else mv, target, 10.0, holding, False)
            at += M
    return at


def test_from_the_voltage_to_balanced():
    log = BalanceLog()
    run(log, [(5, 98.0, 54.0, 40.0, False), (7, 100.0, 54.8, 60.0, True), (200, 100.0, 55.2, lambda i: 80.0 - i, True)])
    s, = log.sessions
    # 80 mV, 1 mV less every minute: below 10 after 71 minutes
    assert (s["start"], s["target"], s["end"], s["result"], s["planned"]) == (T + 5 * M, T + 12 * M, T + 83 * M, "balanced", True)
    assert [(r[0] - s["target"]) // M for r in s["samples"]] == [0, 15, 30, 45, 60, 71]
    assert [r[1] for r in s["samples"]] == [80.0, 65.0, 50.0, 35.0, 20.0, 9.0] and s["samples"][0][2:] == [55.2, 100.0]
    assert log.open is None                         # it stays full: not another one


def test_a_next_one_only_after_it_was_used():
    log = BalanceLog()
    full, used = (30, 100.0, 55.2, 5.0, False), (10, 90.0, 53.0, 3.0, False)
    at = run(log, [full, (20, 98.0, 54.0, 5.0, False), full])
    assert len(log.sessions) == 1 and log.sessions[0]["end"] == log.sessions[0]["target"] and len(log.sessions[0]["samples"]) == 1
    run(log, [used, full], at)
    assert len(log.sessions) == 2 and log.sessions[1]["planned"] is False


def test_the_waiting_time_is_over():
    log = BalanceLog()
    at = run(log, [(120, 100.0, 55.2, 30.0, True)])
    log.step(at, 100.0, 55.2, 28.0, 55.2, 10.0, False, True)
    assert (log.sessions[0]["result"], log.sessions[0]["end"] - log.sessions[0]["target"], log.sessions[0]["samples"][-1][1]) == ("timeout", 120 * M, 28.0)
    # it never got to the voltage: that's known as well
    at = run(log, [(5, 80.0, 52.0, 5.0, False), (60, 100.0, 54.5, 30.0, True)], at + M)
    log.step(at, 100.0, 54.5, 30.0, 55.2, 10.0, False, True)
    assert (log.sessions[1]["target"], log.sessions[1]["samples"], log.sessions[1]["result"]) == (None, [], "timeout")


def test_clouds():
    log = BalanceLog()
    at = run(log, [(30, 99.0, 55.2, 40.0, False), (60, 98.5, 54.0, 15.0, False), (20, 100.0, 55.2, 20.0, False)])
    assert log.sessions == [] and [(r[0] - T) // M for r in log.open["samples"]] == [0, 15, 90, 105]
    at = run(log, [(200, 95.0, 53.0, 4.0, False)], at)
    assert (log.sessions[0]["result"], log.sessions[0]["end"]) == ("stopped", T + 109 * M) and log.open is None
    run(log, [(3, 100.0, 55.2, 5.0, False)], at)
    assert log.sessions[1]["result"] == "balanced"


def test_without_the_sensors_and_over_a_restart():
    log = BalanceLog()
    run(log, [(60, 100.0, None, None, False), (60, 100.0, 55.2, None, False)])
    assert log.open is None and log.sessions == []
    at = run(log, [(20, 100.0, 55.2, 50.0, True)])
    again = BalanceLog()
    again.restore(json.loads(json.dumps(log.as_store())))
    run(again, [(30, 100.0, 55.2, 30.0, True), (1, 100.0, 55.2, 8.0, True)], at + 600)
    assert again.sessions[0]["target"] == T and again.sessions[0]["end"] == T + 60 * M
    for bad in (None, 5, {}, {"sessions": 4}, {"sessions": [4], "open": 5}):
        log = BalanceLog()
        log.restore(bad)
        assert log.sessions == [] and log.open is None
    log.sessions = [{}] * 100
    log.restore({"sessions": [{"start": i} for i in range(100)]})
    assert len(log.sessions) == KEEP


@pytest.mark.parametrize("on", [True, False])
async def test_in_the_cycle(hass, freezer, on):
    def now_is(soc, volts, mv):
        base_states(hass, dt_util.now())
        hass.states.async_set("sensor.soc", str(soc), {"unit_of_measurement": "%", "device_class": "battery"})
        hass.states.async_set("sensor.volts", str(volts), {"unit_of_measurement": "V", "device_class": "voltage"})
        hass.states.async_set("sensor.mv", str(mv), {"unit_of_measurement": "mV"})
    now_is(90, 53.0, 4)
    entry, co = await _entry(hass, {"enable_full_charge_plan": on, "battery_voltage_entity": "sensor.volts", "voltage_diff_entity": "sensor.mv"})
    target = co.get_number("full_charge_target_voltage", 55.2)
    for i in range(40):
        now_is(100, target, 48 - i)
        freezer.tick(timedelta(minutes=1))
        await co.async_refresh()
    d = (await async_get_config_entry_diagnostics(hass, entry))["coordinator"]["balancing"]
    if not on:
        assert d == {"sessions": [], "open": None}
        return
    s, = d["sessions"]
    assert s["result"] == "balanced" and s["samples"][0][1] == 48.0 and s["samples"][-1][1] == 9.0 and s["end"] - s["target"] == 39 * 60
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.data["ess_manager"][entry.entry_id]["coordinator"].balance_log.sessions == d["sessions"]
