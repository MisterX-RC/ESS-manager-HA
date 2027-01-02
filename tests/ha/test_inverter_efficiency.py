"""The inverter's measured efficiency (as of 2026.12.24.4)."""
import json
from datetime import datetime, timedelta

import pytest
from homeassistant.util import dt as dt_util

from custom_components.ess_manager import coordinator as coord
from custom_components.ess_manager.diagnostics import async_get_config_entry_diagnostics
from custom_components.ess_manager.inverter_efficiency import InverterEfficiency, battery_round_trip, fit_loss, known_levels, night, total

from .conftest import base_states
from .test_cycle import _entry

S = 300


def _slots(values, t0=0):
    return {t0 + i * S: v for i, v in enumerate(values)}


NOTHING = {"charge": {}, "discharge": {}, "odd": 0}


def _dark(t):
    return True


def test_charging_and_selling_whatever_the_house_does():
    house = _slots([0.5, 0.5, 2.5, 0.4, 0.4, 3.0, 0.5, 0.5, 0.5, 0.5])
    dc = _slots([6.0] * 5 + [-5.0] * 5)
    ac_in = {t: house[t] + (v / 0.93 if v > 0 else v * 0.94) for t, v in dc.items()}
    got = night(ac_in, house, dc, _dark)
    # without the first and last, and the two around the change
    assert got["charge"]["7"][0] == 3 and got["discharge"]["6"][0] == 3 and not got["odd"]
    m = InverterEfficiency()
    m.use(["x"])
    m.add(0, 86400, got)
    d = m.as_dict()
    assert d["charge"]["percent"] == pytest.approx(93.0, abs=0.1) and d["discharge"]["percent"] == pytest.approx(94.0, abs=0.1)
    assert d["charge"]["by_power"][0]["kw"] == "6-8" and d["charge"]["minutes"] == 15
    json.dumps(d)


def test_what_doesnt_count():
    flat = _slots([3.0] * 5)
    ac = _slots([3.2] * 5)
    by_day = night(ac, None, flat, lambda t: False)
    assert by_day["charge"] == {} and by_day["day"]["charge"]["4"][0] == 3     # daylight is kept apart
    assert night(_slots([3.2, 3.2]), None, flat, _dark)["charge"]["4"][0] == 1    # a gap in a sensor
    assert night(_slots([-3.2] * 5), None, flat, _dark)["odd"] == 3            # its direction reversed
    assert night(_slots([0.1] * 5), None, _slots([0.05] * 5), _dark) == {**NOTHING, "high_odd": 0, "day": NOTHING}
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
    assert (d["charge"]["lowest_day"], d["charge"]["middle_day"], d["charge"]["highest_day"]) == (90.0, 91.0, 92.0)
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
    assert got["charge"]["percent"] == pytest.approx(92.0, abs=0.1) and got["charge"]["days"] == 4
    # power the inverters don't see, by day only: left out, and the card asks
    assert got["daylight"]["state"] == "differs" and got["daylight"]["odd_minutes"] > 1000
    small = got["discharge"]["by_power"][0]
    assert got["discharge"]["percent"] is None and small["kw"] == "0.5-1" and small["percent"] == pytest.approx(85.0, abs=0.1)
    freezer.move_to(now + timedelta(days=1))
    await co.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(asked) == 5 and co.inverter_efficiency.as_dict()["days"] == 5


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
    assert full["inverter_dc_solar"] is False
    res = await flow.async_step_system(full)
    assert res["step_id"] != "system" and flow._data["inverter_ac_out_entities"] == SENSORS["inverter_ac_out_entities"]
    form = await flow.async_step_system()
    # and emptied again
    assert form["data_schema"]({**full, "inverter_ac_in_entities": []})["inverter_ac_in_entities"] == []


# -- the chart: the loss line, and the battery's own round trip --
def test_the_loss_line():
    true = (0.07, 0.022, 0.0035)
    pts = [(p, true[0] + true[1] * p + true[2] * p * p, 30.0) for p in (0.35, 0.8, 1.5, 3.0, 5.5, 9.0)]
    assert fit_loss(pts) == pytest.approx(true, abs=1e-5)
    assert fit_loss(pts[:2]) is None
    # noise never gives a negative part: no efficiency that rises forever, or above 100 %
    got = fit_loss([(1.0, 0.10, 1), (3.0, 0.12, 1), (6.0, 0.13, 1)])
    assert min(got) >= 0 and got[0] > 0
    assert fit_loss([(1.0, 0.0, 1), (3.0, 0.0, 1), (6.0, 0.0, 1)]) == [0, 0, 0]


def _days(value, n=90):
    return {i * 86400: value for i in range(n)}


def test_the_battery_there_and_back():
    # 10 kWh a day in, 9.6 out, the same level at the start and the end
    got = battery_round_trip(_days(10.0), _days(9.6), _days(0.4 / 24), 50.0, 50.0, 30.0)
    assert got["percent"] == pytest.approx(96.0, abs=0.05) and got["days"] == 90
    # empty at the start and full at the end: that's not a loss
    e, more = 0.96 ** 0.5, 27.0
    out = (900 * e - more) * e
    got = battery_round_trip(_days(10.0), _days(out / 90), _days((900 - out) / 90 / 24), 5.0, 95.0, 30.0)
    assert got["percent"] == pytest.approx(96.0, abs=0.05)


@pytest.mark.parametrize("change,reason", [
    (dict(charged=_days(10.0, 10)), "too_little"),
    (dict(charged=_days(1.0), discharged=_days(0.96)), "too_little"),
    (dict(shunt_kw={}), "no_shunt"),
    (dict(charged=_days(10.8), discharged=_days(9.0)), "ac_side"),          # the inverter's loss is in it
    (dict(shunt_kw=_days(0.1)), "meters_differ"),
    (dict(soc0=None), "no_soc"),
    (dict(discharged=_days(10.2), shunt_kw=_days(-0.2 / 24)), "implausible"),
])
def test_the_battery_cant_be_worked_out(change, reason):
    args = {**dict(charged=_days(10.0), discharged=_days(9.6), shunt_kw=_days(0.4 / 24), soc0=50.0, soc1=50.0, capacity_kwh=30.0), **change}
    got = battery_round_trip(**args)
    assert got["reason"] == reason and "percent" not in got


def test_for_the_card():
    m = InverterEfficiency()
    assert m.card() is None
    m.use(["a"])
    assert m.card()["charge"] == {"percent": None, "days": 0, "points": [], "loss": None, "together": None}
    m.add(1, 2, {"charge": {"3": [6, 1.5 / 0.93, 1.5], "4": [6, 3 / 0.94, 3.0], "5": [6, 4 / 0.93, 4.0], "1": [2, 1.0, 0.5]},
                 "discharge": {"1": [6, 0.3, 0.35]}, "odd": 0})
    m.take_battery(2, {"days": 90, "percent": 96.0})
    c = m.card()
    json.dumps(c)
    assert [p[0] for p in c["charge"]["points"]] == [3.0, 6.0, 8.0] and c["charge"]["loss"]      # too few slots: not a point
    assert c["charge"]["together"] == pytest.approx(c["charge"]["percent"] * 0.96 ** 0.5, abs=0.1)
    assert c["discharge"]["percent"] is None and c["discharge"]["together"] is None and not c["odd"]
    assert c is m.card()                                                    # not worked out every minute
    m.add(2, 3, {"charge": {}, "discharge": {}, "odd": 100})
    assert m.card()["odd"]


async def test_the_battery_in_the_cycle(hass, freezer, monkeypatch):
    from homeassistant.util import dt as u

    now = datetime(2026, 12, 10, 12, 30, tzinfo=u.get_default_time_zone())
    freezer.move_to(now)
    asked = []

    async def none(*args):
        return {}

    async def prefs(_hass):
        return {"energy_sources": [{"type": "battery", "stat_energy_from": "sensor.out", "stat_energy_to": "sensor.in"}]}

    async def daily(_hass, sums, means, start, end):
        asked.append((start, end))
        days = [int(start.timestamp()) + i * 86400 for i in range((end - start).days)]
        return {"sensor.in": {d: 10.0 for d in days}, "sensor.out": {d: 9.6 for d in days},
                "sensor.shunt": {d: -0.4 / 24 for d in days}}

    async def means(_hass, ids, start, end, field="mean"):
        # the level is known from 15:00 on the first day
        return {i: {t: 50.0 for t in range(int(start.timestamp()) + 15 * 3600, int(end.timestamp()), 3600)} for i in ids}

    monkeypatch.setattr(coord, "async_fetch_5min_stats", none)
    monkeypatch.setattr(coord, "async_get_energy_prefs", prefs)
    monkeypatch.setattr(coord, "async_fetch_daily", daily)
    monkeypatch.setattr(coord, "async_fetch_hourly_means", means)
    base_states(hass, now)
    _, co = await _entry(hass, {**SENSORS, "charge_efficiency_percent": 90, "discharge_efficiency_percent": 95})
    await hass.async_block_till_done(wait_background_tasks=True)
    await co.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(asked) == 1 and (asked[0][1] - asked[0][0]).days == 90 and asked[0][1].hour == 0
    status = next(s for s in hass.states.async_all("sensor") if "card_entities" in s.attributes)
    eff = status.attributes["efficiency"]
    assert eff["battery"]["percent"] == pytest.approx(96.0, abs=0.1) and eff["set"] == [90, 95]
    assert eff["battery"]["days"] == 89
    assert set(eff["missing"]) == {*SENSORS["inverter_ac_in_entities"], *SENSORS["inverter_ac_out_entities"], "sensor.shunt"}


# -- daylight counts too (as of 2026.12.24.5) --
def _a_day(mppt=0.0, clipped=False, night_charge=True, loss=lambda p: 0.15 + 0.02 * p + 0.003 * p * p):
    """Noon to noon: the sun (on an AC inverter at AC-out) charges, the house
    empties the battery, a charge from the grid at night."""
    ac_in, ac_out, dc = {}, {}, {}
    for i in range(288):
        t, hour = i * S, (12 + i / 12) % 24
        light = 8 <= hour < 18
        house = 0.5 + 0.3 * (i % 3)
        sun = max(0.0, 7 - abs(hour - 13) * 1.4) if light else 0.0
        if light:
            batt = sun * 0.8 if sun > 0.4 else -1.3
        else:
            batt = 5.0 if night_charge and 2 <= hour < 5 else -1.2
        into = batt - (mppt if light else 0.0)                       # what the inverter itself does
        ac = into + loss(abs(into)) if into > 0 else -(abs(into) - loss(abs(into))) if into < 0 else 0.0
        out = house - sun
        ac_in[t], ac_out[t], dc[t] = ac + out, max(out, 0.0) if clipped else out, batt
    return night(ac_in, ac_out, dc, lambda t: not 8 <= (12 + t / 3600) % 24 < 18)


def _measured(result, dc_solar=False):
    m = InverterEfficiency()
    m.use(["a"], dc_solar)
    for i in range(3):
        m.add(i, i + 1, result)
    return m


def test_the_sun_on_an_ac_inverter():
    dark, both = _measured(_a_day(), True).card(), _measured(_a_day()).card()
    assert both["daylight"] == "used" and dark["daylight"] == "dc_solar" and not both["odd"]
    assert both["days"] == dark["days"] == 3
    assert len(dark["charge"]["points"]) == 1 and len(both["charge"]["points"]) >= 3        # over far more powers
    assert dark["charge"]["loss"] is None and both["charge"]["loss"]
    # and every point is right
    for p, percent in both["charge"]["points"]:
        assert percent == pytest.approx(100 * p / (p + 0.15 + 0.02 * p + 0.003 * p * p), abs=1.0)


def test_a_summer_without_a_charge_at_night():
    c = _measured(_a_day(night_charge=False)).card()
    assert c["daylight"] == "used" and len(c["charge"]["points"]) >= 3


@pytest.mark.parametrize("change", [dict(mppt=0.5), dict(mppt=1.0), dict(mppt=3.0), dict(clipped=True), dict(mppt=1.0, night_charge=False)])
def test_daylight_that_isnt_right(change):
    """An overlooked solar charger, or an AC-out that never goes below zero."""
    m, dark = _measured(_a_day(**change)), _measured(_a_day(**change), True).card()
    c = m.card()
    assert c["daylight"] == "differs" and not c["odd"]
    assert c["charge"] == dark["charge"] and c["discharge"] == dark["discharge"]
    json.dumps(m.as_dict())


def test_the_switch_needs_no_new_measurement():
    m = _measured(_a_day())
    before = m.card()
    m.use(["a"], True)
    assert m.nights and m.until == 3 and m.card()["daylight"] == "dc_solar"
    m.use(["a"], False)
    assert m.card() == before


async def test_the_switch_in_the_cycle(hass):
    base_states(hass, dt_util.now())
    _, co = await _entry(hass, {**SENSORS, "inverter_dc_solar": True})
    assert co.inverter_efficiency.dc_solar and co.inverter_efficiency.card()["daylight"] == "dc_solar"


# -- the days with a known battery level (2026.12.24.6) --
def test_the_level_at_the_start_and_the_end():
    H, D = 3600, 86400
    days = {i * D: (i + 1) * D for i in range(5)}
    soc = {t: 10.0 + t / D for t in range(0, 5 * D, H)}
    assert known_levels(days, soc) == (0, 4 * D, 10.0, pytest.approx(10 + 119 / 24))
    late = {t: v for t, v in soc.items() if t >= 15 * H}                    # began during the first day
    assert known_levels(days, late)[:3] == (D, 4 * D, 11.0)
    early = {t: v for t, v in soc.items() if t < 4 * D + 10 * H}            # nothing at the end of the last
    assert known_levels(days, early)[:2] == (0, 3 * D)
    assert known_levels(days, {}) is None and known_levels({}, soc) is None
    assert known_levels(days, {12 * H: 50.0}) is None


def test_no_level_is_tried_again_after_the_update():
    m = InverterEfficiency()
    m.use(["a"])
    m.add(1, 2, None)
    m.take_battery(2, {"reason": "no_soc"})
    again = InverterEfficiency()
    again.restore(json.loads(json.dumps(m.as_store())))
    assert again.until == 2 and again.battery_until == 0
    m.take_battery(2, {"days": 90, "percent": 96.0})
    again.restore(m.as_store())
    assert again.battery_until == 2


def test_a_power_doesnt_expire():
    """Not used for 45 nights: its last measurement counts until there's a newer one (as of 2027.1.0-b3)."""
    from custom_components.ess_manager.inverter_efficiency import KEEP_NIGHTS, InverterEfficiency, band
    row = lambda kw, n=4, loss=1.1: {str(band(kw)): [n, kw * loss * n / 12, kw * n / 12]}  # noqa: E731
    of = lambda charge, **day: {"charge": charge, "discharge": {}, "odd": 1, "day": {"charge": day.get("day", {}), "discharge": {}, "odd": 0}}  # noqa: E731
    m = InverterEfficiency()
    m.use(["x"])
    m.add(0, 1, of({**row(3.5), **row(7.0)}))
    m.add(1, 2, of(row(3.5, loss=1.2), day=row(1.5)))
    for i in range(2, 200):
        m.add(i, i + 1, of(row(7.0)))
    assert [p[0] for p in m.card()["charge"]["points"]] == [1.5, 3.5, 7.0]
    # one night of it, the newest; and of what's measured since, nothing old
    assert len(m.nights) == KEEP_NIGHTS + 1 and set(m.nights["1"]["charge"]) == {str(band(3.5))} and m.nights["1"]["odd"] == 0
    again = InverterEfficiency()
    again.restore(m.as_store())
    again.use(["x"])
    assert again.card()["charge"]["points"] == m.card()["charge"]["points"]
    # measured again: that's what counts
    m.add(200, 201, of(row(3.5, loss=1.05)))
    for i in range(201, 203):
        m.add(i, i + 1, of(row(7.0)))
    assert dict(map(tuple, m.card()["charge"]["points"]))[3.5] == 95.2 and set(m.nights["1"]["charge"]) == set()
    m.use(["y"])
    assert not m.nights
