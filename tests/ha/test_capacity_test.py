"""The yearly capacity test (as of 2026.12.25): the day it looks for, the
question, the test itself on a simulated battery, and what it does with the
outcome."""
from datetime import date, datetime, timedelta

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ess_manager import capacity_test as ct

from .conftest import BASE_DATA, base_states

SUN = {7: 0.4, 8: 1.5, 9: 3.0, 10: 4.5, 11: 6.0, 12: 6.5, 13: 6.5, 14: 6.0, 15: 5.0, 16: 3.5, 17: 2.0, 18: 0.8}
DATA = {
    **BASE_DATA, "low_cell_voltage_entity": "sensor.low_cell", "battery_power_entity": "sensor.bat_power",
    "battery_power_sign": "charge_positive", "enable_full_charge_plan": False, "battery_capacity_kwh": 30.0,
    "max_soc_percent": 105, "min_soc_percent": 30, "max_battery_charge_speed_kw": 8, "max_battery_discharge_speed_kw": 10,
    "charge_efficiency_percent": 95, "discharge_efficiency_percent": 95, "enable_spike_plan": False,
}


# -- the conversion --------------------------------------------------------------
def test_conversion():
    assert ct.convert_soc(100, 8) == 100 and ct.convert_soc(8, 8) == 0 and ct.convert_soc(5, 8) == 0
    assert ct.convert_soc(54, 8) == 50 and ct.convert_capacity(30, 8) == 27.6
    assert ct.convert_soc(42, None) == 42 and ct.convert_capacity(30, None) == 30
    assert ct.stop_allowed(2.6, 2.5) and not ct.stop_allowed(2.55, 2.5)


# -- a day that suits ----------------------------------------------------------------
def _inp(hour=20, sun=1.0, price=0.25, day_price=0.05, tomorrow=True, **extra):
    now = datetime(2027, 4, 20, hour, 0, tzinfo=dt_util.get_time_zone("Europe/Amsterdam"))
    net, mid = [], []
    level, levels = 29.0, []
    for h in range(121):
        at = now + timedelta(hours=h)
        s = SUN.get(at.hour, 0.0) * sun
        mid.append(s)
        net.append(s - 0.4)
        level = min(max(level + s - 0.4, 0), 30)
        levels.append(level)
    sell = [day_price if 10 <= (q // 4) % 24 < 17 else price for q in range(192 if tomorrow else 96)]
    return {"now": now, "cur_unit": hour * 4, "net": net, "low": ct.careful_net(net, mid, None), "levels": levels,
            "level_now": 29.0, "capacity": 30.0, "high": 31.5, "sell": sell, "power": 4.0, "night_power": None,
            "max_charge": 8.0, "house_ce": 1.0, "house_de": 1.0, "ce": 0.95, "de": 0.95, "reserve_hours": 12,
            "full_at": int(now.timestamp()) - 7200, "busy": [], **extra}


def _local(ts):
    return datetime.fromtimestamp(ts, dt_util.get_time_zone("Europe/Amsterdam"))


def test_a_sunny_day_suits():
    inp = _inp()
    c = ct.candidate(date(2027, 4, 21), inp)
    assert ct.suits(c)
    # empty when the sun takes over (07:00) plus half an hour, and as much earlier as 27 kWh takes at 4 kW
    assert _local(c["end"]).strftime("%H:%M") == "07:30"
    assert _local(c["start"]).strftime("%H:%M") == "00:30"
    assert c["gain"] > 2


@pytest.mark.parametrize("change,why", [
    ({"sun": 0.6}, "sun"), ({"sun": 0.05}, "sun"), ({"price": 0.03}, "price"), ({"tomorrow": False}, "price"),
    ({"full_at": None}, "charged"), ({"busy": [(1808287200, 1808290800)]}, "free"),
])
def test_what_makes_a_day_unsuitable(change, why):
    c = ct.candidate(date(2027, 4, 21), _inp(**change))
    assert not ct.suits(c) and ct.why_not(c) == why
    if "tomorrow" in change:
        assert c["price"] is None       # not known yet isn't the same as not good


def test_the_night_limit_starts_earlier():
    slow = ct.candidate(date(2027, 4, 21), _inp(night_power=2.5))
    fast = ct.candidate(date(2027, 4, 21), _inp())
    assert slow["start"] < fast["start"] and slow["end"] == fast["end"]


def test_the_forecast_with_the_test_in_it():
    inp = _inp()
    c = ct.candidate(date(2027, 4, 21), inp)
    out = ct.overlay(inp["levels"], inp, c["start"], c["end"])
    assert len(out) == len(inp["levels"]) and out[:4] == inp["levels"][:4]
    at = [datetime.fromtimestamp(inp["now"].timestamp() + (h + 1) * 3600).timestamp() for h in range(121)]
    assert min(v for v, t in zip(out, at) if t < c["end"] + 3600) < 2.0
    assert out[23] == pytest.approx(30, abs=0.5)        # full again in the evening
    assert out[40:] == inp["levels"][40:]


def test_once_a_calendar_year():
    t, tz = ct.CapacityTest(), dt_util.get_time_zone("Europe/Amsterdam")
    assert t.due(datetime(2027, 6, 1, tzinfo=tz))
    t.last = {"at": int(datetime(2027, 6, 1, tzinfo=tz).timestamp()), "empty": 8.0}
    assert not t.due(datetime(2027, 12, 31, 23, 59, tzinfo=tz))
    assert t.due(datetime(2028, 1, 1, 0, 1, tzinfo=tz))     # again from 1 January


def test_an_odd_outcome_is_repeated_first():
    t, now = ct.CapacityTest(), dt_util.now()
    def run(e):
        t.phase, t.run = "running", {"soc0": 90.0, "kwh": 20.0, "refill_ok": False}
        t._finish(now, e)
    run(26.0)
    assert t.empty is None and t.odd["empty"] == 26.0 and t.last is None and t.due(now)
    run(24.0)                                               # the same again: it counts
    assert t.empty == 24.0 and t.odd is None and not t.due(now)
    run(27.0)
    assert t.empty == 27.0                                  # a bit more a year later is normal
    run(45.0)
    assert t.empty == 27.0 and t.odd["empty"] == 45.0


def test_the_smartshunt_check():
    def after(per_pct):
        t = ct.CapacityTest()
        t.empty, t.last = 8.0, {"at": 0, "empty": 8.0, "per_pct": 0.30}
        assert t.adjusted(30.0, 60.0, dt_util.now()) == 27.6
        assert t.soc(8.0) == 0 and t.capacity(27.6) == 27.6     # careful until it's full once
        t.check_step(1.0, 1.0)
        assert t.check["pct"] == 0
        t.note_soc(100.0, dt_util.now())
        assert t.soc(50.0) == 50.0
        for _ in range(40):
            t.check_step(per_pct, 1.0)
        return t.show
    assert after(0.276) == "adjusted" and after(0.30) == "mismatch"


# -- in Home Assistant, on a simulated battery ---------------------------------------------
class House:
    """A 30 kWh setting, a battery that's really empty at 8 %."""

    def __init__(self, hass, freezer, empty=8.0):
        self.hass, self.freezer, self.empty = hass, freezer, empty
        self.soc, self.power_w, self.setpoint_w, self.volts = 100.0, 0.0, 0.0, 3.3
        self.track = []

    def sun_kw(self, at):
        return SUN.get(at.hour, 0.0)

    def states(self):
        now = dt_util.now()
        start = dt_util.start_of_local_day(now)
        self.hass.states.async_set("sensor.helios_forecast_power_now", "0", {"forecast": [
            {"datetime": (start + timedelta(minutes=15 * i)).isoformat(),
             "watts": self.sun_kw(start + timedelta(minutes=15 * i)) * 1000} for i in range(96 * 5)],
            "unit_of_measurement": "W"})
        day = [0.05 if 10 <= q // 4 < 17 else 0.25 for q in range(96)]
        self.hass.states.async_set("sensor.price", "0.25", {"today": day, "tomorrow": day, "tomorrow_valid": True,
                                                            "unit_of_measurement": "EUR/kWh"})
        self.meters()

    def meters(self):
        s = self.hass.states
        s.async_set("sensor.soc", f"{self.soc:.1f}", {"unit_of_measurement": "%", "device_class": "battery"}, force_update=True)
        s.async_set("sensor.bat_power", f"{self.power_w:.0f}", {"unit_of_measurement": "W", "device_class": "power"}, force_update=True)
        s.async_set("sensor.low_cell", f"{self.volts:.3f}", {"unit_of_measurement": "V"}, force_update=True)

    def go(self, seconds, usage_kw=0.4):
        """The inverter follows the grid setpoint; the SOC counts with 30 kWh."""
        self.setpoint_w = float(self.hass.states.get("number.gx_setpoint").state)
        self.freezer.tick(timedelta(seconds=seconds))
        sun = self.sun_kw(dt_util.now())
        self.power_w = min(max(self.setpoint_w + (sun - usage_kw) * 1000, -10000), 8000)
        if self.soc >= 100 and self.power_w > 0:
            self.power_w = 0
        self.soc = min(self.soc + self.power_w * seconds / 3.6e6 / 30 * 100, 100)
        left = self.soc - self.empty
        load = max(-self.power_w, 0) / 4000
        self.volts = 3.28 - 0.04 * load if left > 6 else 2.8 + 0.08 * max(left, -2) - 0.10 * (load - 0.3)
        self.meters()


async def _setup(hass, freezer, at, extra=None):
    freezer.move_to(dt_util.as_utc(at.replace(tzinfo=dt_util.get_default_time_zone())))
    base_states(hass, dt_util.now())
    house = House(hass, freezer)
    house.states()
    calls, notes = [], []

    async def set_value(call):
        calls.append(call.data["value"])
        hass.states.async_set("number.gx_setpoint", str(call.data["value"]), hass.states.get("number.gx_setpoint").attributes)

    async def phone(call):
        notes.append(dict(call.data))

    hass.services.async_register("notify", "mobile_app_phone", phone)
    entry = MockConfigEntry(domain="ess_manager", version=2, title="Thuis",
                            data={**DATA, "capacity_test_notify_services": ["mobile_app_phone"], **(extra or {})})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    # the number platform registers its own set_value: only the target's calls are the inverter's
    real = hass.services.async_services()["number"]["set_value"].job.target

    async def both(call):
        ids = call.data["entity_id"]
        if "number.gx_setpoint" in (ids if isinstance(ids, list) else [ids]):
            await set_value(call)
        else:
            await real(call)
    hass.services.async_register("number", "set_value", both)
    co = hass.data["ess_manager"][entry.entry_id]["coordinator"]
    co._async_get_measured_usage_forecast = _usage
    return entry, co, house, notes


async def _usage(conf, now):
    return [0.4] * 121


async def _cycle(hass, co):
    await co.async_refresh()
    await hass.async_block_till_done()


async def _on(hass):
    ent = next(s.entity_id for s in hass.states.async_all("switch") if s.entity_id.endswith("capacity_test"))
    await hass.services.async_call("switch", "turn_on", {"entity_id": ent}, blocking=True)
    await hass.async_block_till_done()
    return ent


async def _run_until(hass, co, house, stop, limit=1500):
    for _ in range(limit):
        for _ in range(4):
            house.go(15)
            await co.async_fast_control()
        await _cycle(hass, co)
        house.track.append((dt_util.now(), co.data["control_action"], house.soc, house.power_w, house.volts))
        if stop():
            return
    raise AssertionError(f"never: {house.track[-1]} {co.ctest.as_store()}")


async def test_the_whole_test(hass, freezer):
    entry, co, house, notes = await _setup(hass, freezer, datetime(2027, 4, 20, 19, 0))
    await _cycle(hass, co)
    assert co.data["capacity_test"]["on"] is False and co.data["capacity_test"]["state"] is None and not notes
    await _on(hass)
    await _cycle(hass, co)
    seen = co.data["capacity_test"]
    assert seen["state"] == "possible" and seen["day"] == "2027-04-21", (seen, co.data["card_plans"]["all"])
    assert len(notes) == 1 and [a["title"] for a in notes[0]["data"]["actions"]] == ["Allow", "Skip"]
    await _cycle(hass, co)
    assert len(notes) == 1                                       # asked once
    before = co.data["battery_forecast_adjusted"]
    hass.bus.async_fire("mobile_app_notification_action", {"action": notes[0]["data"]["actions"][0]["action"]})
    await hass.async_block_till_done()
    assert co.data["capacity_test"]["state"] == "allowed"
    assert min(co.data["battery_forecast_adjusted"][:15]) < 3 < min(before[:15])       # shown in the forecast

    freezer.move_to(dt_util.as_utc(datetime(2027, 4, 21, 1, 0, tzinfo=dt_util.get_default_time_zone())))
    house.states()
    house.soc = 92.0
    await _cycle(hass, co)
    assert co.data["control_action"] != "capacity_test"
    await _run_until(hass, co, house, lambda: co.data["control_action"] == "capacity_test")
    began = dt_util.now()
    assert 1 <= began.hour <= 5
    assert co.data["system_status"] == "Capacity test"
    await _run_until(hass, co, house, lambda: not co.ctest.running)
    ran = [r for r in house.track if r[1] == "capacity_test" and r[2] > 12][3:]
    assert len(ran) > 60 and all(-4300 < r[3] < -3700 for r in ran)     # steady, whatever the house takes
    assert min(r[4] for r in house.track) > 2.6                 # far from the battery's own cut-off
    # the outcome: empty at about 8 %
    assert co.ctest.last["empty"] == pytest.approx(8.0, abs=1.6)
    e = co.ctest.empty
    assert co.data["capacity_kwh"] == pytest.approx(30 * (1 - e / 100), abs=0.05)
    assert co.data["battery_soc_percent"] < 1
    assert "empty" in notes[-1]["message"] and len(notes) == 2
    # the sun goes into the battery first; the house takes the grid, nothing is bought for the battery
    low = house.soc
    mark = len(house.track)
    await _run_until(hass, co, house, lambda: co.ctest.phase is None)
    after = house.track[mark:]
    assert {r[1] for r in after[:-1]} == {"grid_use"} and min(r[2] for r in after) > low - 0.7
    assert dt_util.now().hour < 12
    assert co.data["low_charge_plan"]["active"] is False
    # full again the same day
    await _run_until(hass, co, house, lambda: house.soc >= 99.9 or dt_util.now().hour == 23)
    assert house.soc >= 99.9 and co.data["battery_soc_percent"] > 99.5
    assert not {"charge", "negative_price_charge"} & {r[1] for r in house.track}
    assert co.ctest.due(dt_util.now()) is False and co.data["capacity_test"]["state"] is None

    # for the plan check none of this is a problem of the inverter
    assert co.data["follow"]["state"] == "ok" and not co.data["follow"]["events"]
    assert not [c for c in co.data["follow"]["changes"] if began.timestamp() <= c["at"] <= co.ctest.last["at"]]

    # the SmartShunt changed: its capacity over, the conversion off, and back again
    status = next(s.entity_id for s in hass.states.async_all("sensor") if "card_entities" in s.attributes)
    async def press(what):
        await hass.services.async_call("ess_manager", "capacity_test", {"entity_id": status, "action": what}, blocking=True)
        await hass.async_block_till_done()
    await press("adjusted")
    assert co._numbers["battery_capacity_kwh"].native_value == round(30 * (1 - e / 100), 1)
    assert co.ctest.empty is None and co.data["capacity_kwh"] == co._numbers["battery_capacity_kwh"].native_value
    await press("undo")
    assert co._numbers["battery_capacity_kwh"].native_value == 30 and co.ctest.empty == e
    with pytest.raises(ServiceValidationError):
        await press("undo")
    # hidden on the card, and back again from the settings screen
    await press("hide")
    assert co.data["capacity_test"]["show"] is None and co.ctest.empty == e
    await press("show")
    assert co.data["capacity_test"]["show"] == "result"


async def _started(hass, freezer, extra=None):
    entry, co, house, notes = await _setup(hass, freezer, datetime(2027, 4, 20, 19, 0), extra)
    switch = await _on(hass)
    await _cycle(hass, co)
    await co.async_capacity_test_action("allow")
    freezer.move_to(dt_util.as_utc(datetime.fromtimestamp(co.ctest.start - 120, dt_util.UTC)))
    house.states()
    house.soc = 46.0
    house.meters()
    await _run_until(hass, co, house, lambda: co.ctest.running, 200)
    await _run_until(hass, co, house, lambda: len(house.track) > 20, 200)
    assert co.data["control_action"] == "capacity_test"
    return entry, co, house, notes, switch


async def test_switched_off_during_the_test(hass, freezer):
    entry, co, house, notes, switch = await _started(hass, freezer)
    count = len(notes)
    await hass.services.async_call("switch", "turn_off", {"entity_id": switch}, blocking=True)
    await hass.async_block_till_done()
    await _cycle(hass, co)
    assert not co.ctest.busy and co.data["control_action"] != "capacity_test" and co.ctest.last is None
    assert len(notes) == count


async def test_the_cell_sensor_gone(hass, freezer):
    entry, co, house, notes, _ = await _started(hass, freezer)
    house.meters = lambda: (House.meters(house), hass.states.async_set("sensor.low_cell", "unavailable"))
    await _run_until(hass, co, house, lambda: not co.ctest.running, 3)
    assert co.data["control_action"] != "capacity_test" and co.ctest.last is None
    assert "sensor" in notes[-1]["message"]
    assert co.data["capacity_test"]["message"]["reason"] == "sensor"


async def test_automatic_control_off_and_a_failed_cycle(hass, freezer):
    entry, co, house, notes, _ = await _started(hass, freezer)
    co.controller.enabled = False
    await _cycle(hass, co)
    assert not co.ctest.running and co.data["capacity_test"]["message"]["reason"] == "control_off"


async def test_a_failed_cycle_stops_it(hass, freezer):
    entry, co, house, notes, _ = await _started(hass, freezer)
    hass.states.async_set("sensor.soc", "unavailable")
    await _cycle(hass, co)
    assert not co.ctest.running and co._fast is None
    assert float(hass.states.get("number.gx_setpoint").state) == co.control_settings().idle_value


async def test_not_started_when_the_sun_is_gone(hass, freezer):
    entry, co, house, notes = await _setup(hass, freezer, datetime(2027, 4, 20, 19, 0))
    await _on(hass)
    await _cycle(hass, co)
    await co.async_capacity_test_action("allow")
    house.sun_kw = lambda at: SUN.get(at.hour, 0.0) * 0.4
    freezer.move_to(dt_util.as_utc(datetime.fromtimestamp(co.ctest.start + 60, dt_util.UTC)))
    house.states()
    await _cycle(hass, co)
    assert not co.ctest.running and co.ctest.allowed is None
    assert "sun" in notes[-1]["message"] and co.data["capacity_test"]["message"]["kind"] == "not_started"


async def test_the_settings(hass, freezer):
    entry, co, house, _ = await _setup(hass, freezer, datetime(2027, 4, 20, 19, 0))
    status = next(s for s in hass.states.async_all("sensor") if "card_entities" in s.attributes)
    assert "capacity_test_stop_voltage" not in status.attributes["card_entities"]["settings"]
    await _on(hass)
    await _cycle(hass, co)
    ids = hass.states.get(status.entity_id).attributes["card_entities"]["settings"]
    assert co._ctest_volts() == (2.8, 2.5) and co._ctest_power_kw(DATA) == 4.0
    with pytest.raises(ServiceValidationError):
        await co._numbers["capacity_test_stop_voltage"].async_set_native_value(2.55)
    await co._numbers["capacity_test_cutoff_voltage"].async_set_native_value(3.0)
    assert co._numbers["capacity_test_stop_voltage"].native_value == 3.3
    assert "capacity_test_stop_voltage" in ids and "capacity_test" in ids


async def test_no_cell_sensor_no_switch(hass, freezer):
    entry, co, house, _ = await _setup(hass, freezer, datetime(2027, 4, 20, 19, 0), {"low_cell_voltage_entity": None})
    with pytest.raises(ServiceValidationError):
        await _on(hass)
    await _cycle(hass, co)
    assert co.data["capacity_test"]["missing"] == "cell" and co.data["capacity_test"]["on"] is False
