"""The speed per charge and sale, and what else builds on the measured
efficiency (as of 2026.12.40) - pace.py."""
from datetime import datetime, timedelta

import pytest
from homeassistant.exceptions import ServiceValidationError, Unauthorized
from homeassistant.core import Context
from homeassistant.util import dt as dt_util

from custom_components.ess_manager import coordinator as coord, pace
from custom_components.ess_manager.inverter_efficiency import band

from .conftest import base_states
from .test_night_battery import _bat, _entry

SWITCHES = {k: f"switch.thuis_{n}" for k, n in (
    ("charge", "dynamic_charge_speed"), ("discharge", "dynamic_discharge_speed"), ("try", "measure_missing_powers"))}


def _found(points, loss=(0.05, 0.0, 0.033)):
    return {"points": [[p, 90.0] for p in points], "loss": list(loss)}


# -- the rules by themselves --
def test_which_powers_have_to_be_measured():
    assert pace.needed_bands(5.5) == [(1.0, 2.0), (2.0, 4.0), (4.0, 5.5)]
    assert pace.needed_bands(15.0)[-1] == (10.0, 15.0) and pace.needed_bands(4.1)[-1] == (2.0, 4.0)
    c = pace.Curve("charge", _found([1.3, 5.0]), 5.5)
    assert not c.ready and c.speeds() == [] and pace.missing_powers(c) == [3.0]
    assert pace.Curve("charge", _found([1.3, 3.0, 5.0]), 5.5).ready
    assert not pace.Curve("charge", _found([1.3, 3.0, 5.0]), 5.5, usable=False).ready
    assert not pace.Curve("charge", None, 5.5).ready
    assert not pace.Curve("charge", _found([0.3]), 0.4).ready           # nothing to choose from


def test_less_than_one_percent_is_the_same():
    steep = pace.Curve("charge", _found([1.3, 3.0, 5.0]), 5.5)
    assert steep.speeds() == [4.1, 2.8, 1.9]
    even = pace.Curve("charge", _found([1.3, 3.0, 5.0], (0.05, 0.04, 0.001)), 5.5)
    assert even.ready and even.speeds() == [] and even.as_dict()["even"]
    # a bit of a difference: only the speeds that are a percent better
    some = pace.Curve("charge", _found([1.3, 3.0, 5.0], (0.05, 0.0, 0.0045)), 5.5)
    assert 4.1 not in some.speeds() and 1.9 in some.speeds()
    sale = pace.Curve("discharge", _found([1.3, 3.0, 5.0], (0.05, 0.01, 0.0002)), 6.0)
    assert sale.ready and sale.speeds() == []


def test_the_inverters_own_usage_is_no_loss_of_a_slow_charge():
    a = pace.Curve("charge", _found([1.3, 3.0, 5.0], (0.05, 0.0, 0.03)), 5.5)
    b = pace.Curve("charge", _found([1.3, 3.0, 5.0], (0.50, 0.0, 0.03)), 5.5)
    assert a.efficiency(1.0) == b.efficiency(1.0) > a.efficiency(5.0)


def test_not_slower_than_what_is_measured():
    c = pace.Curve("charge", _found([1.95, 3.5, 5.0]), 4.4)
    assert min(c.speeds()) >= 0.9 * 1.95


def test_the_cheapest_charge():
    # 10 kWh for 3.00: 2 % less is chosen, a cent isn't; less energy counts at the same price
    assert pace.pick_charge((3.0, 10.0), [(2.99, 10.0), (2.94, 10.0)]) == 1
    assert pace.pick_charge((3.0, 10.0), [(2.99, 10.0)]) is None
    assert pace.pick_charge((3.0, 10.0), [(2.70, 9.0)]) is None
    assert pace.pick_charge((3.0, 10.0), [(1.0, 5.0)]) is None          # doesn't bring in what's needed
    assert pace.pick_charge((0.0, 0.0), [(0.0, 0.0)]) is None


def test_the_best_sale():
    full = {"active": True, "planned_kwh": 5.0, "blocks": [{"start_unit": 0, "end_unit": 2, "kwh": 5.0}]}
    slow = {**full, "blocks": [{"start_unit": 0, "end_unit": 4, "kwh": 5.0}]}
    flat, peak = [0.3] * 4, [0.3, 0.3, 0.2, 0.2]
    value = lambda p, prices, e: pace.sale_value(p, prices, e)  # noqa: E731
    assert pace.pick_sale(full, value(full, flat, 0.93), [(slow, value(slow, flat, 0.96))]) == 0
    assert pace.pick_sale(full, value(full, peak, 0.93), [(slow, value(slow, peak, 0.96))]) is None
    assert pace.pick_sale(full, value(full, flat, 0.93), [({**slow, "planned_kwh": 3.0}, 0.99)]) is None


def _trial(prices=None, dark=lambda u: True, busy=lambda u: False, speed=lambda u: 5.5, side="charge", **plan):
    p = {"active": True, "start_unit": 8, "end_unit": 14, "breach_unit": 40,
         "blocks": [{"start_unit": 8, "end_unit": 14, "kwh": 7.0, "rates": [1.2] * 6}], **plan}
    return pace.plan_trial(p, side, [3.0], 8, 8, speed, dark, prices or [0.2] * 96, busy, 0.9)


def test_half_an_hour_on_a_missing_power():
    got = _trial()
    assert got["trial"]["kw"] == 3.0 and got["trial"]["end_unit"] - got["trial"]["start_unit"] == 2
    assert got["end_unit"] == 15 == got["blocks"][0]["end_unit"] and len(got["blocks"][0]["rates"]) == 7
    # in the quarters where it costs least
    prices = [0.2] * 96
    prices[11] = prices[12] = 0.22
    assert _trial(prices)["trial"]["start_unit"] == 11
    assert pace.battery_kw(_trial(prices), 11) == 3.0 and pace.battery_kw(_trial(prices), 13) is None
    # a sale: the cheapest quarters of it
    assert _trial(prices, side="discharge")["trial"]["start_unit"] in (8, 9, 13)


@pytest.mark.parametrize("change", [
    dict(dark=lambda u: False), dict(busy=lambda u: u == 14), dict(speed=lambda u: 3.2), dict(breach_unit=14),
    dict(prices=[0.2] * 14 + [0.5] * 82), dict(prices=[0.2] * 14),
    dict(blocks=[{"start_unit": 8, "end_unit": 14, "kwh": 7.0, "rates": [1.2] * 6}, {"start_unit": 14, "end_unit": 20, "kwh": 1.0}]),
])
def test_no_trial_when_it_doesnt_suit(change):
    assert _trial(**change) is None


def test_when_the_percentages_can_be_taken_over():
    side = {"days": 8, "together": 86.8}
    card = {"battery": {"percent": 97.0}, "charge": side, "discharge": {**side, "together": 92.1}, "missing": [], "odd": False}
    assert pace.adoptable(card) == {"charge": 87.0, "discharge": 92.0}
    assert pace.adoptable({**card, "charge": {**side, "days": 5}}) == {"days": 2}
    assert pace.adoptable({**card, "battery": {"reason": "no_meters"}}) == {}
    assert pace.adoptable({**card, "odd": True}) == {} == pace.adoptable(None)


# -- in the cycle --
def _measure(co, powers=(1.3, 3.0, 5.0), a=0.05, c=0.033, days=8):
    m = co.inverter_efficiency
    m.use(["x"])
    m.take_battery(1, {"days": 90, "percent": 97.0})
    sides = {side: {str(band(p)): [12, p + s * (a + c * p * p), p] for p in powers} for side, s in (("charge", 1), ("discharge", -1))}
    for i in range(days):
        m.add(i, i + 1, {**sides, "odd": 0, "day": {"charge": {}, "discharge": {}, "odd": 0}})


async def _charging(hass, freezer, monkeypatch, powers=(1.3, 3.0, 5.0), hour=2, extra=None, on=("charge",), cheap=12):
    monkeypatch.setattr(coord.EssManagerCoordinator, "_maybe_measure_efficiency", lambda self, conf, now: None)
    hass.config.latitude, hass.config.longitude = 52.0, 5.0
    tz = dt_util.get_default_time_zone()
    freezer.move_to(dt_util.as_utc(datetime(2026, 12, 9, hour, 1, tzinfo=tz)))
    now = dt_util.now()
    base_states(hass, now)
    q = hour * 4
    today = [0.40] * 96
    today[q:q + cheap] = [0.10] * cheap
    hass.states.async_set("sensor.price", "0.1", {"today": today, "tomorrow": [0.40] * 96, "tomorrow_valid": True,
                                                 "unit_of_measurement": "EUR/kWh"})
    hass.states.async_set("sensor.soc", "40", {"unit_of_measurement": "%", "device_class": "battery"})
    _bat(hass, 0)
    entry, co = await _entry(hass, {"night_limit_enabled": False, "min_soc_percent": 50.0, "max_battery_charge_speed_kw": 5.5,
                                    "max_battery_discharge_speed_kw": 6.0, **(extra or {})})
    _measure(co, powers)
    for key in on:
        await hass.services.async_call("switch", "turn_on", {"entity_id": SWITCHES[key]}, blocking=True)
    co.request_replan()
    await co.async_refresh()
    await hass.async_block_till_done()
    return entry, co


async def test_a_charge_takes_its_time(hass, freezer, monkeypatch):
    _, co = await _charging(hass, freezer, monkeypatch)
    plan = co._low_charge_plan
    assert co.data["control_action"] == "charge" and plan["battery_kw"] in (4.1, 2.8, 1.9)
    kw = plan["battery_kw"]
    # by day as well the setpoint follows the battery: the house comes from the grid on top
    for w in (kw * 1000 - 800, kw * 1000 - 200, kw * 1000):
        _bat(hass, w)
        freezer.tick(timedelta(minutes=1))
        await co.async_refresh()
    held = co.data["control_power_kw"]
    assert held > kw
    _bat(hass, kw * 1000)
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    assert co.data["control_power_kw"] == held and co._low_charge_plan["battery_kw"] == kw      # it keeps its speed
    # the sun charges it faster than that: nothing is sold for it
    for _ in range(12):
        _bat(hass, 9000)
        freezer.tick(timedelta(seconds=20))
        await co.async_fast_control()
    assert co._night_loop["kw"] == 0.0
    # switched off: at the set speed again
    await hass.services.async_call("switch", "turn_off", {"entity_id": SWITCHES["charge"]}, blocking=True)
    await co.async_refresh()
    assert "battery_kw" not in co._low_charge_plan and co._night_loop is None


@pytest.mark.parametrize("change", [dict(on=()), dict(powers=(1.3, 5.0))])
async def test_the_set_speed_without_the_switch_or_a_power(hass, freezer, monkeypatch, change):
    _, co = await _charging(hass, freezer, monkeypatch, **change)
    assert co.data["control_action"] == "charge" and "battery_kw" not in co._low_charge_plan and co._night_loop is None


async def test_switched_on_before_its_learned(hass, freezer, monkeypatch):
    """The set speed until the last power is measured, then by itself."""
    _, co = await _charging(hass, freezer, monkeypatch, powers=(1.3, 5.0))
    assert hass.states.get(SWITCHES["charge"]).state == "on" and "battery_kw" not in co._low_charge_plan
    _measure(co)
    co.request_replan()
    await co.async_refresh()
    assert co._low_charge_plan["battery_kw"] in (4.1, 2.8, 1.9)


async def test_the_night_limit_stays_the_highest(hass, freezer, monkeypatch):
    _, co = await _charging(hass, freezer, monkeypatch, extra={"night_limit_enabled": True, "night_charge_speed_kw": 1.2})
    assert co.data["control_action"] == "charge"
    _bat(hass, 1200)
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    held = co._night_loop["kw"]
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    assert co._night_loop["kw"] == held         # 1.2 kW at the battery is where it settles


async def test_a_missing_power_is_tried_once(hass, freezer, monkeypatch):
    _, co = await _charging(hass, freezer, monkeypatch, powers=(1.3, 5.0), on=("try",))
    trial = co._low_charge_plan["trial"]
    assert trial["kw"] == 3.0
    status = next(s for s in hass.states.async_all("sensor") if "card_entities" in s.attributes)
    assert status.attributes["efficiency"]["trials"] == {"charge": 3.0}
    assert set(status.attributes["card_entities"]["settings"]) >= {"dynamic_charge", "dynamic_discharge", "try_powers"}
    start = trial["start_unit"] - co._low_charge_plan["start_unit"]
    freezer.tick(timedelta(minutes=15 * start))
    _bat(hass, 3000)
    await co.async_refresh()
    assert co._low_charge_plan["trial"] == trial and co._night_loop is not None and "charge:3" in co._tried_powers
    freezer.tick(timedelta(minutes=30))
    await co.async_refresh()
    if co.data["control_action"] == "charge":
        assert co._night_loop is None
    # planned again the same night: not once more
    co.request_replan()
    await co.async_refresh()
    assert not co._low_charge_plan.get("trial")


async def test_no_trial_by_day(hass, freezer, monkeypatch):
    _, co = await _charging(hass, freezer, monkeypatch, powers=(1.3, 5.0), on=("try",), hour=11)
    assert co.data["control_action"] == "charge" and co._low_charge_plan["trial"] is None and not co._tried_powers


async def test_the_measured_percentages_in_the_settings(hass, freezer, monkeypatch, hass_admin_user, hass_read_only_user):
    entry, co = await _charging(hass, freezer, monkeypatch, on=())
    status = next(s.entity_id for s in hass.states.async_all("sensor") if "card_entities" in s.attributes)
    want = pace.adoptable(co.inverter_efficiency.card())
    with pytest.raises(Unauthorized):
        await hass.services.async_call("ess_manager", "adopt_efficiency", {"entity_id": status}, blocking=True,
                                       context=Context(user_id=hass_read_only_user.id))
    assert "charge_efficiency_percent" not in entry.options
    await hass.services.async_call("ess_manager", "adopt_efficiency", {"entity_id": status}, blocking=True,
                                   context=Context(user_id=hass_admin_user.id))
    await hass.async_block_till_done()
    assert (entry.options["charge_efficiency_percent"], entry.options["discharge_efficiency_percent"]) == (want["charge"], want["discharge"])
    assert hass.states.get(status).attributes["efficiency"]["set"] == [want["charge"], want["discharge"]]
    co.inverter_efficiency.use(["y"])
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call("ess_manager", "adopt_efficiency", {"entity_id": status}, blocking=True)
