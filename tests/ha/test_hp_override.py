"""2026.12.10: a temporary heat pump temperature (actions heat_pump_override /
heat_pump_override_end) and the change of the wanted temperature in floor
control (the target's own correction and the safety net wait until the room
followed)."""
from datetime import datetime, timedelta

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .conftest import BASE_DATA, base_states
from .test_floor import _floor_a
from .test_heatpump import HP_DATA
from .test_steering import _weather


def _climate(hass, calls):
    async def set_temperature(call):
        calls.append(call.data["temperature"])
        st = hass.states.get("climate.house")
        hass.states.async_set("climate.house", st.state, {**st.attributes, "temperature": call.data["temperature"]})

    hass.services.async_register("climate", "set_temperature", set_temperature)


async def _steered(hass, freezer):
    tz = dt_util.get_default_time_zone()
    freezer.move_to(dt_util.as_utc(datetime(2026, 11, 9, 10, 2, tzinfo=tz)))
    now = dt_util.now()
    base_states(hass, now)
    for eid, val in (("sensor.qube_heat", "100"), ("sensor.outdoor", "5"), ("sensor.indoor", "20.4")):
        hass.states.async_set(eid, val, {"unit_of_measurement": "kWh" if "heat" in eid else "°C"})
    hass.states.async_set("climate.house", "heat", {"hvac_action": "idle", "temperature": 19.0, "current_temperature": 20.4,
                                                     "target_temp_step": 0.5})
    _weather(hass, now)
    calls = []
    _climate(hass, calls)
    entry = MockConfigEntry(domain="ess_manager", version=2, title="Thuis", data={**BASE_DATA, **HP_DATA, "hp_buffer_enabled": True})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    co = hass.data["ess_manager"][entry.entry_id]["coordinator"]
    return co, calls


async def test_override_sets_the_thermostat_at_once_and_ends(hass, freezer):
    co, calls = await _steered(hass, freezer)
    # steering off: refused
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call("ess_manager", "heat_pump_override", {"temperature": 17}, blocking=True)
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.thuis_heat_pump_steering"}, blocking=True)
    await co.async_refresh()
    assert calls == [20.5]
    # an end time in the past: refused
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call("ess_manager", "heat_pump_override",
                                       {"temperature": 17, "until": dt_util.now() - timedelta(hours=1)}, blocking=True)
    # on: the thermostat at once, day and night, the numbers untouched
    await hass.services.async_call("ess_manager", "heat_pump_override", {"temperature": 17}, blocking=True)
    assert calls[-1] == 17.0
    assert hass.states.get("number.thuis_heat_pump_day_temperature").state == "20.5"
    for _ in range(3):
        freezer.tick(timedelta(hours=5))
        await co.async_refresh()
    assert calls[-1] == 17.0 and co.hp.override["t"] == 17.0          # past the night switch (22:00): still 17
    hm = co.data["heat_pump"]["house_model"]
    assert hm["override"]["t"] == 17.0 and hm["override"]["until"] is None
    assert "override" in co.hp.as_store()
    # ended by hand: the normal temperature at once (night now: 19)
    await hass.services.async_call("ess_manager", "heat_pump_override_end", {}, blocking=True)
    assert calls[-1] == 19.0 and co.hp.override == {} and co.hp.override_last["why"] == "by hand"

    # with an end time (no floor model to warm up with): ends at the end time
    until = dt_util.now() + timedelta(hours=3)
    await hass.services.async_call("ess_manager", "heat_pump_override", {"temperature": 16, "until": until}, blocking=True)
    assert calls[-1] == 16.0
    freezer.tick(timedelta(hours=2))
    await co.async_refresh()
    assert calls[-1] == 16.0
    freezer.tick(timedelta(hours=1, minutes=1))
    await co.async_refresh()
    assert co.hp.override == {} and co.hp.override_last["why"] == "until" and calls[-1] != 16.0

    # steering switched off: the override ends with it
    await hass.services.async_call("ess_manager", "heat_pump_override", {"temperature": 16}, blocking=True)
    await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.thuis_heat_pump_steering"}, blocking=True)
    await co.async_refresh()
    assert co.hp.override == {} and co.hp.override_last["why"] == "steering off"


async def test_floor_change_of_target_holds_the_correction_and_the_safety_net(hass, freezer, monkeypatch):
    """The wanted temperature 4 degC lower: the room stays far above it for days -
    no fallback to the thermostat and no day error while it follows; once there,
    both count again (a room 1.2 too warm for 3 hours trips the safety net)."""
    from custom_components.ess_manager import floor_control

    co, _ = await _floor_a(hass, freezer)
    monkeypatch.setattr(floor_control, "effective_stage", lambda *a, **k: ("full", []))
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    assert co.floor.stable_target == 21.0 and co.floor.transition is None
    hass.states.async_set("climate.house", "heat", {"hvac_action": "idle", "temperature": 17.0, "current_temperature": 20.8})
    for _ in range(5 * 60):
        freezer.tick(timedelta(minutes=1))
        await co.async_refresh()
    fl = co.data["heat_pump"]["floor"]
    assert fl["stage"] == "full" and fl["rc"]["fallback_until"] is None and fl["rc"]["too_warm_since"] is None
    assert fl["rc"]["transition"]["to"] == 17.0 and fl["rc"]["transition"]["from_c"] == 21.0
    assert co.floor.rc_day.get("s", 0.0) == 0.0 and co.floor.rc_day.get("change_s", 0.0) >= 3.5 * 3600
    # the room got there: counted again
    hass.states.async_set("sensor.indoor", "17.1", {"unit_of_measurement": "°C"})
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    assert co.floor.transition is None and co.floor.stable_target == 17.0
    # too warm while the target holds: the safety net works as before
    hass.states.async_set("sensor.indoor", "18.4", {"unit_of_measurement": "°C"})
    for _ in range(3 * 60 + 3):
        freezer.tick(timedelta(minutes=1))
        await co.async_refresh()
    assert co.data["heat_pump"]["floor"]["rc"]["fallback_until"]


async def test_override_with_an_end_time_warms_up_in_time(hass, freezer, monkeypatch):
    """With an end time the floor-and-room model works out the warm-up at the
    heat pump's power and lets the override go that many hours x 1.5 before it."""
    from custom_components.ess_manager import floor_control, heat_override

    co, _ = await _floor_a(hass, freezer, extra={"hp_buffer_enabled": True})
    monkeypatch.setattr(floor_control, "effective_stage", lambda *a, **k: ("full", []))
    calls = []
    _climate(hass, calls)
    hass.states.async_set("climate.house", "heat", {"hvac_action": "idle", "temperature": 21.0, "current_temperature": 17.0,
                                                     "target_temp_step": 0.5})
    t0 = dt_util.now().replace(minute=0, second=0, microsecond=0)
    co._hp_hourly = [{"datetime": (t0 + timedelta(hours=i)).isoformat(), "temperature": 2.0, "wind_speed": 0.0}
                     for i in range(120)]
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.thuis_heat_pump_steering"}, blocking=True)
    hass.states.async_set("sensor.indoor", "17.0", {"unit_of_measurement": "°C"})
    co.floor.rc_state = {"tf": 17.5, "tr": 17.0, "sun_f": 0.0}
    until = dt_util.now() + timedelta(hours=60)
    await hass.services.async_call("ess_manager", "heat_pump_override", {"temperature": 17, "until": until}, blocking=True)
    assert calls[-1] == 17.0
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    ov = co.hp.override
    assert ov["warm_hours"] and ov["power_source"] == "learned" and ov["power_kw"] == pytest.approx(4.18)
    assert ov["warm_from"] == pytest.approx(until.timestamp() - heat_override.WARMUP_MARGIN * ov["warm_hours"] * 3600)
    assert co.data["heat_pump"]["house_model"]["override"]["warm_from"] == ov["warm_from"]
    # the plans see the normal temperature from the end time on, the override's before it
    sched = co.hp_schedule(int(t0.timestamp()), 72, dt_util.get_default_time_zone())
    k = int((until.timestamp() - t0.timestamp()) // 3600)
    assert sched[0] == 17.0 and sched[k - 1] == 17.0 and sched[k + 1] != 17.0
    # the warm-up time comes: the override goes, the thermostat back to normal
    freezer.move_to(dt_util.as_utc(datetime.fromtimestamp(ov["warm_from"], dt_util.get_default_time_zone())) + timedelta(minutes=1))
    co.floor.rc_state = {"tf": 17.5, "tr": 17.0, "sun_f": 0.0}
    await co.async_refresh()
    assert co.hp.override == {} and co.hp.override_last["why"] == "warm_up"
    await co.async_refresh()
    assert calls[-1] != 17.0


def test_measured_power_and_warmup():
    from custom_components.ess_manager import heat_override as ho, house_rc

    recs = [{"run_s": 3600, "th_kwh": v, "dhw_s": None} for v in (3.5, 3.7, 3.6)] + [{"run_s": 3600, "th_kwh": 2.0, "dhw_s": 1800}]
    assert ho.measured_power(recs, 4.4) == (3.6, "measured")
    assert ho.measured_power(recs[:2], 4.4) == (4.4, "learned")
    p = [12.08, 9.02, 2.13, 0.066, 0.5, 0.089, 0.99]
    h = ho.warmup_hours(p, {"tf": 18.4, "tr": 18.0, "sun_f": 0.0}, [5.0] * 10, [0.0] * 10, 3.6, 21.0)
    assert 15 <= h <= 40
    assert ho.warmup_hours(p, {"tf": 21.0, "tr": 20.9, "sun_f": 0.0}, [5.0], [0.0], 3.6, 21.0) == 0
    assert ho.warmup_hours(p, {"tf": 18.4, "tr": 18.0, "sun_f": 0.0}, [5.0], [0.0], 0.5, 21.0) == ho.WARMUP_HOURS
    assert ho.warmup_hours(p, {"tf": 18.4, "tr": 18.0}, [], [], 3.6, 21.0) is None
    assert ho.release_at(1000000.0, 10) == 1000000.0 - 1.5 * 10 * 3600
    assert house_rc.NAMES[0] == "Cf"
