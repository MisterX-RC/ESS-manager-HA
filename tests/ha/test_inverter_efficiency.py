"""The inverter's measured efficiency (as of 2026.12.24.4)."""
import json
from datetime import datetime, timedelta

import pytest
from homeassistant.util import dt as dt_util

from custom_components.ess_manager import coordinator as coord
from custom_components.ess_manager.diagnostics import async_get_config_entry_diagnostics
from custom_components.ess_manager.inverter_efficiency import InverterEfficiency, night, total

from .conftest import base_states
from .test_cycle import _entry

S = 300


def _slots(values, t0=0):
    return {t0 + i * S: v for i, v in enumerate(values)}


def _dark(t):
    return True


def test_charging_and_selling_whatever_the_house_does():
    house = _slots([0.5, 0.5, 2.5, 0.4, 0.4, 3.0, 0.5, 0.5, 0.5, 0.5])
    dc = _slots([6.0] * 5 + [-5.0] * 5)
    ac_in = {t: house[t] + (v / 0.93 if v > 0 else v * 0.94) for t, v in dc.items()}
    got = night(ac_in, house, dc, _dark)
    # without the first and last, and the two around the change
    assert got["charge"]["4"][0] == 3 and got["discharge"]["4"][0] == 3 and not got["odd"]
    m = InverterEfficiency()
    m.use(["x"])
    m.add(0, 86400, got)
    d = m.as_dict()
    assert d["charge"]["percent"] == pytest.approx(93.0, abs=0.1) and d["discharge"]["percent"] == pytest.approx(94.0, abs=0.1)
    assert d["charge"]["by_power"][0]["kw"] == "4-7" and d["charge"]["minutes"] == 15
    json.dumps(d)


def test_what_doesnt_count():
    flat = _slots([3.0] * 5)
    ac = _slots([3.2] * 5)
    assert night(ac, None, flat, lambda t: False)["charge"] == {}              # daylight
    assert night(_slots([3.2, 3.2]), None, flat, _dark)["charge"]["3"][0] == 1    # a gap in a sensor
    assert night(_slots([-3.2] * 5), None, flat, _dark)["odd"] == 3            # its direction reversed
    assert night(_slots([0.1] * 5), None, _slots([0.05] * 5), _dark) == {"charge": {}, "discharge": {}, "odd": 0}
    assert night(_slots([1, 2, 3, 4, 5]), None, _slots([1, 2, 3, 4, 5]), _dark)["charge"] == {}     # building up


def test_three_phases():
    assert total([{0: 1.0, S: 1.0}, {0: 2.0, S: 2.0}, {0: 3.0}]) == {0: 6.0}
    assert total([]) == {}


def test_nights_the_store_and_other_sensors():
    m = InverterEfficiency()
    m.use(["a"])
    for i in range(50):
        dc = 90 + i % 3
        m.add(i, i + 1, {"charge": {"4": [6, 100.0, float(dc)]}, "discharge": {}, "odd": 1})
    assert len(m.nights) == 45 and "0" not in m.nights and m.until == 50
    d = m.as_dict()
    assert (d["charge"]["lowest_night"], d["charge"]["middle_night"], d["charge"]["highest_night"]) == (90.0, 91.0, 92.0)
    assert d["discharge"] is None and d["odd_minutes"] == 225
    again = InverterEfficiency()
    again.restore(json.loads(json.dumps(m.as_store())))
    again.use(["a"])
    assert again.as_dict() == d
    again.use(["b"])
    assert not again.nights and again.until == 0
    again.use(None)
    assert again.as_dict() is None


SENSORS = {"inverter_ac_in_entities": ["sensor.in1", "sensor.in2", "sensor.in3"],
           "inverter_ac_out_entities": ["sensor.out1", "sensor.out2", "sensor.out3"],
           "battery_power_entity": "sensor.shunt", "battery_power_sign": "discharge_positive"}


async def test_in_the_cycle(hass, freezer, monkeypatch):
    """Three inverters, the nights the recorder has, once a day."""
    hass.config.latitude, hass.config.longitude = 52.0, 5.0
    now = datetime(2026, 12, 10, 12, 30, tzinfo=dt_util.get_default_time_zone())
    freezer.move_to(now)
    asked = []

    async def stats(hass_, ids, start, end, fields):
        ids = list(ids)
        asked.append((start, end))
        rows = {i: {"mean": {}} for i in ids}
        t = int(start.timestamp())
        while t < end.timestamp():
            hour = dt_util.as_local(dt_util.utc_from_timestamp(t)).hour
            dc = 6.0 if 2 <= hour < 4 else -0.6 if hour >= 18 else 4.0 if 9 <= hour < 16 else 0.05     # by day the sun, past the inverter
            net = dc / 0.92 if hour in (2, 3) else dc * 0.85 if dc < 0 else 0.0
            for n in "123":
                rows[f"sensor.in{n}"]["mean"][t] = (net + 0.9) / 3
                rows[f"sensor.out{n}"]["mean"][t] = 0.3
            rows["sensor.shunt"]["mean"][t] = -dc
            t += S
        return rows

    monkeypatch.setattr(coord, "async_fetch_5min_stats", stats)
    monkeypatch.setattr(coord, "recorder_keep_days", lambda h: 4)
    base_states(hass, now)
    entry, co = await _entry(hass, SENSORS)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(asked) == 4 and all(b - a == timedelta(days=1) and a.hour == 12 for a, b in asked)
    await co.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(asked) == 4                                                  # once a day
    got = (await async_get_config_entry_diagnostics(hass, entry))["coordinator"]["inverter_efficiency"]
    json.dumps(got)
    assert got["error"] is None and got["no_statistics"] == [] and got["odd_minutes"] == 0
    assert got["charge"]["percent"] == pytest.approx(92.0, abs=0.1) and got["charge"]["nights"] == 4
    small = got["discharge"]["by_power"][0]
    assert got["discharge"]["percent"] is None and small["kw"] == "0.5-1" and small["percent"] == pytest.approx(85.0, abs=0.1)
    freezer.move_to(now + timedelta(days=1))
    await co.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(asked) == 5 and co.inverter_efficiency.as_dict()["nights"] == 5


async def test_trouble_never_reaches_the_planning(hass, freezer, monkeypatch):
    now = datetime(2026, 12, 10, 12, 30, tzinfo=dt_util.get_default_time_zone())
    freezer.move_to(now)

    async def broken(*args):
        raise RuntimeError("no recorder")

    monkeypatch.setattr(coord, "async_fetch_5min_stats", broken)
    base_states(hass, now)
    _, co = await _entry(hass, SENSORS)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert co.last_update_success and "no recorder" in co.inverter_efficiency.as_dict()["error"]
    assert co.inverter_efficiency.until == 0


async def test_without_the_sensors_nothing(hass):
    base_states(hass, dt_util.now())
    entry, co = await _entry(hass)
    assert (await async_get_config_entry_diagnostics(hass, entry))["coordinator"]["inverter_efficiency"] is None


def test_the_clock_changes():
    tz = dt_util.get_time_zone("Europe/Amsterdam")
    noon = datetime(2027, 3, 28, 12, tzinfo=tz)
    before = coord._noon_before(noon)
    assert before.hour == 12 and noon.timestamp() - before.timestamp() == 23 * 3600
    assert coord._is_dark(52.0, 5.0, before.timestamp() + 12 * 3600) and not coord._is_dark(52.0, 5.0, noon.timestamp())


async def test_picked_in_configure(hass):
    """Several sensors per side, and they're still there the next time."""
    from .test_flow_and_store import _default, _options_flow

    base_states(hass, dt_util.now())
    entry, _ = await _entry(hass)
    flow = await _options_flow(hass, entry)
    form = await flow.async_step_system()
    assert _default(form, "inverter_ac_in_entities") == []
    picked = {k: SENSORS[k] for k in ("inverter_ac_in_entities", "inverter_ac_out_entities")}
    full = form["data_schema"]({**picked, "battery_power_entity": "sensor.shunt"})
    assert full["inverter_ac_in_entities"] == SENSORS["inverter_ac_in_entities"]
    res = await flow.async_step_system(full)
    assert res["step_id"] != "system" and flow._data["inverter_ac_out_entities"] == SENSORS["inverter_ac_out_entities"]
    form = await flow.async_step_system()
    # and emptied again
    assert form["data_schema"]({**full, "inverter_ac_in_entities": []})["inverter_ac_in_entities"] == []
