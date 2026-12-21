"""Floor control with a Qube (as of 2026.11.13): the heat pump's status and
three-way valve from its device decide which minutes count for the floor."""
from datetime import datetime, timedelta

from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import SupportsResponse
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ess_manager import house_rc

from .conftest import BASE_DATA, base_states, charger_device, record_calls
from .test_heatpump import HP_DATA

FLOOR_DATA = {
    "floor_enabled": True, "floor_return_setpoint_entity": "number.qube_return_sp", "floor_demand_entity": "switch.qube_demand",
    "floor_thermostat_helper_entity": "input_boolean.thermostat_demand", "floor_supply_entity": "sensor.qube_supply",
    "floor_return_entity": "sensor.qube_return", "floor_pump_entity": "sensor.qube_pump",
    "floor_thermal_power_entity": "sensor.qube_power",
}


async def test_qube_status_counts_heating_and_hot_water(hass, freezer):
    tz = dt_util.get_default_time_zone()
    freezer.move_to(dt_util.as_utc(datetime(2026, 11, 9, 10, 0, 30, tzinfo=tz)))
    now = dt_util.now()
    base_states(hass, now)
    for eid, val, unit in (("sensor.qube_heat", "100", "kWh"), ("sensor.outdoor", "5", "°C"), ("sensor.indoor", "20.9", "°C"),
                           ("sensor.qube_supply", "31", "°C"), ("sensor.qube_return", "27", "°C"), ("sensor.qube_pump", "80", "%"),
                           ("sensor.qube_power", "4000", "W"), ("number.qube_return_sp", "28", "°C")):
        hass.states.async_set(eid, val, {"unit_of_measurement": unit})
    hass.states.async_set("switch.qube_demand", "on")
    hass.states.async_set("input_boolean.thermostat_demand", "on")
    hass.states.async_set("climate.house", "heat", {"hvac_action": "heating", "temperature": 21.0, "current_temperature": 20.9})
    device, ids = charger_device(hass, "qube_heatpump", [
        ("sensor", "q-status", "status_heatpump", "qube_status"),
        ("sensor", "q-valve", "threeway_valve_status", "qube_valve"),
    ])
    hass.states.async_set(ids["qube_status"], "heating")
    hass.states.async_set(ids["qube_valve"], "ch")

    async def forecasts(call):
        base = dt_util.start_of_local_day(now)
        if call.data["type"] == "daily":
            return {"weather.home": {"forecast": [{"datetime": (base + timedelta(days=k, hours=12)).isoformat(),
                                                   "temperature": 6.0, "templow": 2.0} for k in range(6)]}}
        return {"weather.home": {"forecast": []}}

    hass.services.async_register("weather", "get_forecasts", forecasts, supports_response=SupportsResponse.ONLY)
    entry = MockConfigEntry(domain="ess_manager", version=2, title="Thuis",
                            data={**BASE_DATA, **HP_DATA, **FLOOR_DATA, "floor_qube_device": device})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = hass.data["ess_manager"][entry.entry_id]["coordinator"]
    assert coordinator.floor_configured()

    # 10:00-11:00 heating the floor, then hot water from 11:00
    for minute in range(1, 80):
        freezer.tick(timedelta(minutes=1))
        if minute == 60:
            hass.states.async_set(ids["qube_status"], "heating_dhw")
            hass.states.async_set(ids["qube_valve"], "dhw")
        await coordinator.async_refresh()
    h10 = int(datetime(2026, 11, 9, 10, tzinfo=tz).timestamp())
    rec = next(r for r in coordinator.floor.records if r["h"] == h10)
    assert rec["heat_s"] >= 3300 and not rec.get("dhw_s")
    acc = coordinator.floor.acc
    assert acc["h"] == h10 + 3600 and acc.get("dhw_s", 0) >= 15 * 60 and not acc.get("heat_s")
    floor_attr = coordinator.data["heat_pump"]["floor"]
    assert floor_attr["stage"] == "watch"


# --- 2026.11.33 -------------------------------------------------------------------------------------------
# A's floor model (diagnostics 12 Nov); the house model's heat plan fixed: 3.26 kW -> return setpoint 26.5
A_MODEL = {"u": 0.4332, "delta": 3.86, "p_min": 3.26, "p_max": 4.18, "n": 31, "err": 0.087, "ok": True, "slab": False}


async def _floor_a(hass, freezer, ret="27.4", extra=None):
    tz = dt_util.get_default_time_zone()
    freezer.move_to(dt_util.as_utc(datetime(2026, 11, 11, 6, 0, 30, tzinfo=tz)))
    now = dt_util.now()
    base_states(hass, now)
    for eid, val, unit in (("sensor.qube_heat", "100", "kWh"), ("sensor.outdoor", "2", "°C"), ("sensor.indoor", "20.8", "°C"),
                           ("sensor.qube_supply", "31", "°C"), ("sensor.qube_return", ret, "°C"), ("sensor.qube_pump", "80", "%"),
                           ("sensor.qube_power", "3700", "W")):
        hass.states.async_set(eid, val, {"unit_of_measurement": unit})
    hass.states.async_set("number.qube_return_sp", "27.5", {"unit_of_measurement": "°C", "min": 20.0, "max": 65.0, "step": 0.5})
    hass.states.async_set("switch.qube_demand", "on")
    hass.states.async_set("input_boolean.thermostat_demand", "on")
    hass.states.async_set("climate.house", "heat", {"hvac_action": "heating", "temperature": 21.0, "current_temperature": 20.8})

    async def forecasts(call):
        return {"weather.home": {"forecast": []}}

    hass.services.async_register("weather", "get_forecasts", forecasts, supports_response=SupportsResponse.ONLY)
    entry = MockConfigEntry(domain="ess_manager", version=2, title="Thuis", data={**BASE_DATA, **HP_DATA, **FLOOR_DATA, **(extra or {})})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    calls = []
    record_calls(hass, "number", "set_value", calls)
    co = hass.data["ess_manager"][entry.entry_id]["coordinator"]
    co.floor.refit = lambda now_ts: None
    co.floor.model = dict(A_MODEL)
    co.hp.plan_heat = lambda *a, **k: {"temps": [20.8] * 25, "q_el": [1.0] * 24, "q_th": [3.26] * 24}
    # (2026.11.70) the floor-and-room model fits and plans 3.26 kW an hour
    co.floor.rc = {"ok": True, "params": dict(zip(house_rc.NAMES, house_rc.START)), "day": dt_util.now().date().isoformat()}
    co._floor_rc_plan = lambda *a, **k: {"q": [3.26] * 30, "temps": [20.8] * 30}
    co.floor_mode = "full"
    return co, calls


async def test_floor_response_kept_over_a_missing_input_and_a_restart(hass, freezer):
    """A, 11 Nov: one cycle with a Qube sensor not there (after the restart for
    the update) started the response check over - the running hours were lost."""
    co, _ = await _floor_a(hass, freezer)
    for _ in range(3 * 60 + 5):
        freezer.tick(timedelta(minutes=1))
        await co.async_refresh()
    since = co.floor.setpoint_since
    n = co.data["heat_pump"]["floor"]["response"]["n"]
    assert co.floor.stage == "setpoint" and since and n >= 2

    # an input missing for one cycle: handed back for that minute, the count stays
    hass.states.async_set("sensor.qube_supply", "unavailable")
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    assert co.floor.stage == "watch" and co.data["heat_pump"]["floor"]["waiting"] == ["inputs"]
    hass.states.async_set("sensor.qube_supply", "31", {"unit_of_measurement": "°C"})
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    assert co.floor.stage == "setpoint" and co.floor.setpoint_since == since
    assert co.data["heat_pump"]["floor"]["response"]["n"] == n

    # a restart: stopped (handed back), restored from the store, the first cycle without the Qube's sensor
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    assert co.floor.stage == "watch"
    stored = co.floor.as_store()
    co.floor.restore(stored)
    hass.states.async_set("sensor.qube_supply", "unavailable")
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    hass.states.async_set("sensor.qube_supply", "31", {"unit_of_measurement": "°C"})
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    assert co.floor.stage == "setpoint" and co.floor.setpoint_since == since
    assert co.data["heat_pump"]["floor"]["response"]["n"] == n

    # floor control set to watch by hand: then it starts over
    co.floor_mode = "watch"
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    assert co.floor.setpoint_since is None
    co.floor_mode = "full"
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    assert co.floor.setpoint_since > since and co.data["heat_pump"]["floor"]["response"]["n"] == 0


async def test_floor_return_setpoint_follows_the_return_while_running(hass, freezer):
    """2026.11.70 (Timo, measured on the Qube): while the compressor runs the
    return setpoint never goes below the return - the heat pump stopped and
    started every 25 minutes when it did - up at once as the return rises; a
    stop by itself with the heat demand on raises the margin a step; off:
    straight to the planned setpoint."""
    co, calls = await _floor_a(hass, freezer, ret="27.4")
    await co.async_refresh()
    now = co.data["heat_pump"]["floor"]["now"]
    assert now["sp_goal"] == 26.5 and now["compressor_running"] is True
    assert now["sp_planned"] == 27.5 and not calls                 # 27.4 -> stays at 27.5, not down to 27.0
    # the return rises during the run: the setpoint goes along at once
    hass.states.async_set("sensor.qube_return", "27.8", {"unit_of_measurement": "°C"})
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    assert calls[-1][2]["value"] == 28.0
    # it stops by itself all the same (heat demand still on): counted, margin up a step
    hass.states.async_set("sensor.qube_power", "0", {"unit_of_measurement": "W"})
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    rc = co.data["heat_pump"]["floor"]["rc"]
    assert rc["runs_today"]["short"] == 1 and rc["return_margin_c"] == 0.5
    # off: straight to the planned setpoint
    freezer.tick(timedelta(minutes=6))
    await co.async_refresh()
    assert co.data["heat_pump"]["floor"]["now"]["compressor_running"] is False
    assert calls[-1][2]["value"] == 26.5
    # running again: the return plus the margin (27.8 + 0.5 -> 28.5)
    hass.states.async_set("sensor.qube_power", "3500", {"unit_of_measurement": "W"})
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    assert calls[-1][2]["value"] == 28.5 and co.data["heat_pump"]["floor"]["rc"]["runs_today"]["starts"] >= 1


async def test_floor_full_hours_kept_for_the_house_model(hass, freezer, monkeypatch):
    """2026.11.35: the hours ESS Manager switches the heat demand itself (full)
    are kept per hour - the house model's self-check plays them as ESS
    Manager plans them, not with the learned thermostat."""
    from custom_components.ess_manager import floor_control

    co, _ = await _floor_a(hass, freezer)
    switch_calls = []
    record_calls(hass, "switch", "turn_on", switch_calls)
    record_calls(hass, "switch", "turn_off", switch_calls)
    monkeypatch.setattr(floor_control, "effective_stage", lambda *a, **k: ("full", []))
    for _ in range(30):
        freezer.tick(timedelta(minutes=1))
        await co.async_refresh()
    assert co.floor.stage == "full" and co.hp.ess_switches
    ess = co.hp.thermostat_series("ess")
    assert 25 * 60 <= sum(ess.values()) <= 30 * 60
    # stored with the heat pump's data
    assert co.hp.as_store()["thermo"]["ess"]

    # back to the thermostat: nothing counted any more
    co.floor_mode = "setpoint"
    monkeypatch.setattr(floor_control, "effective_stage", lambda *a, **k: ("setpoint", []))
    before = sum(co.hp.thermostat_series("ess").values())
    for _ in range(10):
        freezer.tick(timedelta(minutes=1))
        await co.async_refresh()
    assert not co.hp.ess_switches and sum(co.hp.thermostat_series("ess").values()) == before


async def test_floor_minimum_floor_temperature_needs_a_sensor(hass, freezer):
    """2026.11.70 (Timo): the minimum floor temperature only with a floor sensor
    - without one the setting is shown as needing it and asks for nothing: no
    higher return setpoint, no heat in the plan."""
    co, calls = await _floor_a(hass, freezer)
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    sp_off = co.data["heat_pump"]["floor"]["now"]["sp_planned"]
    await co._numbers["floor_min_temperature"].async_set_native_value(32.0)
    freezer.tick(timedelta(minutes=6))
    await co.async_refresh()
    fl = co.data["heat_pump"]["floor"]
    mf = fl["min_floor"]
    assert mf["t_c"] == 32.0 and mf["mode"] == "no_sensor" and not mf["active"] and mf["sp_min"] is None
    assert co.hp.floor_min is None and fl["now"]["sp_planned"] == sp_off and mf["comfort_band_c"] == 1.0


async def test_floor_sensor_minimum_measured_and_model_fallback(hass, freezer, monkeypatch):
    """2026.11.61 (Timo): with a floor sensor the minimum floor temperature is the
    measured floor, watched every cycle - too cold: heat demand on in full even
    with nothing planned and the room 1.3 too warm (the minimum asks for heat:
    off only at 2 degC too warm); warm enough again: off after the minimum run.
    The screed's emission in use while it fits and the sensor has a value, else
    the room's."""
    from custom_components.ess_manager import floor_control

    co, _ = await _floor_a(hass, freezer, extra={"floor_slab_entity": "sensor.qube_slab"})
    hass.states.async_set("sensor.qube_slab", "22.5", {"unit_of_measurement": "°C"})
    hass.states.async_set("sensor.indoor", "22.3", {"unit_of_measurement": "°C"})
    hass.states.async_set("switch.qube_demand", "off")
    co.floor.model = {**A_MODEL, "slab_fit": {"u": 0.7, "err": 0.1, "n": 40, "ok": True}}
    co.hp.plan_heat = lambda *a, **k: {"temps": [22.3] * 25, "q_el": [0.0] * 24, "q_th": [0.0] * 24}
    monkeypatch.setattr(floor_control, "effective_stage", lambda *a, **k: ("full", []))
    switch_calls = []
    record_calls(hass, "switch", "turn_on", switch_calls)
    record_calls(hass, "switch", "turn_off", switch_calls)
    await co._numbers["floor_min_temperature"].async_set_native_value(23.0)
    for _ in range(25):
        freezer.tick(timedelta(minutes=1))
        await co.async_refresh()
    fl = co.data["heat_pump"]["floor"]
    mf = fl["min_floor"]
    assert mf["mode"] == "measured" and mf["sensor"] and mf["t_slab"] == 22.5 and mf["floor_cold"]
    assert mf["comfort_band_c"] == 2.0
    assert fl["model"]["ref"] == "slab" and fl["model"]["u"] == 0.7 and fl["model"]["room_fit"]["u"] == A_MODEL["u"]
    # 1/0.4332 = 1/0.7 + 1/k -> k = 1.14
    assert abs(mf["k"] - 1.137) < 0.01
    assert fl["now"]["would_heat"] and fl["now"]["reason"] in ("floor_cold", "running")
    assert any(c[1] == "turn_on" and c[2].get("entity_id") == "switch.qube_demand" for c in switch_calls)

    # warm enough again (minimum + 0.2): off once the minimum run (45 min) is over, not before
    hass.states.async_set("switch.qube_demand", "on")
    hass.states.async_set("sensor.qube_slab", "23.3", {"unit_of_measurement": "°C"})
    switch_calls.clear()
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    assert not co.data["heat_pump"]["floor"]["min_floor"]["floor_cold"]
    for _ in range(50):
        freezer.tick(timedelta(minutes=1))
        await co.async_refresh()
    assert any(c[1] == "turn_off" and c[2].get("entity_id") == "switch.qube_demand" for c in switch_calls)

    # the sensor drops out: the room's emission (not the screed's U against the room), the minimum planned
    hass.states.async_set("sensor.qube_slab", "unavailable")
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    fl = co.data["heat_pump"]["floor"]
    assert fl["model"]["ref"] == "room" and fl["model"]["u"] == A_MODEL["u"] and fl["model"]["ref_reason"] == "sensor_unavailable"
    assert fl["min_floor"]["mode"] == "sensor_unavailable" and not fl["min_floor"]["floor_cold"]
    assert fl["stage"] == "full" and co.hp.floor_min is None


async def test_floor_minimum_only_below_the_heating_limit(hass, freezer, monkeypatch):
    """2026.11.62 (Timo): the minimum floor temperature only counts while today's
    mean outdoor temperature is below the heating limit the day model learned -
    on warm days (summer) it asks for nothing, the setting stays."""
    co, _ = await _floor_a(hass, freezer, extra={"floor_slab_entity": "sensor.qube_slab"})
    hass.states.async_set("sensor.qube_slab", "23.0", {"unit_of_measurement": "°C"})
    today = dt_util.now().date()
    # a learned day model: ~0.6 kWh per degree day below ~14 degC
    co.hp.journal = sorted(
        [{"d": (today - timedelta(days=i)).isoformat(), "t": t, "e": round(max(0.6 * (14.0 - t), 0.0) + 0.04, 3)}
         for i, t in enumerate([(i * 37) % 22 - 2.0 for i in range(1, 80)], start=1)], key=lambda r: r["d"])
    co.hp.dirty = True
    day_t = {"t": 16.0}

    async def weather(conf, now, tz):
        return {today.isoformat(): {"t": day_t["t"], "w": 0.0}}

    monkeypatch.setattr(co, "_async_hp_weather", weather)
    await co._numbers["floor_min_temperature"].async_set_native_value(22.5)
    for _ in range(3):
        freezer.tick(timedelta(minutes=1))
        await co.async_refresh()
    tb = co.data["heat_pump"]["model"]["balance_temp_c"]
    assert 12.0 <= tb <= 16.0
    mf = co.data["heat_pump"]["floor"]["min_floor"]
    if day_t["t"] < tb:
        day_t["t"] = tb + 2.0
        freezer.tick(timedelta(minutes=1))
        await co.async_refresh()
        mf = co.data["heat_pump"]["floor"]["min_floor"]
    assert mf["t_c"] == 22.5 and mf["mode"] == "off_season" and not mf["active"]
    assert mf["season"]["heating"] is False and mf["season"]["balance_c"] == round(tb, 1)
    assert co.hp.floor_min is None and mf["comfort_band_c"] == 1.0

    # a cold day: the minimum counts again (the setting was kept)
    day_t["t"] = tb - 6.0
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    mf = co.data["heat_pump"]["floor"]["min_floor"]
    assert mf["mode"] == "measured" and mf["active"] and mf["season"]["heating"] is True
    assert co.hp.floor_min is not None and co.hp.floor_min["t"] == 22.5


async def test_floor_full_hours_without_a_minimum_floor_heat(hass, freezer, monkeypatch):
    """2026.11.70: without a floor sensor the minimum asks no heat - the hours
    ESS Manager switches are kept with none."""
    from custom_components.ess_manager import floor_control

    co, _ = await _floor_a(hass, freezer)
    monkeypatch.setattr(floor_control, "effective_stage", lambda *a, **k: ("full", []))
    await co._numbers["floor_min_temperature"].async_set_native_value(22.5)
    for _ in range(20):
        freezer.tick(timedelta(minutes=1))
        await co.async_refresh()
    assert co.floor.stage == "full" and co.hp.floor_min is None
    assert co.hp.thermostat_series("ess") and not any(co.hp.thermostat_series("ess_min").values())


async def test_floor_plans_with_the_floor_room_model_and_steps_back_on_a_bad_outcome(hass, freezer, monkeypatch):
    """2026.11.70: full steers by the floor-and-room model's own plan (no fixed
    plan here) - the observer follows the room, the plan covers the next 30
    hours; the safety net: the room 0.7 too cold for 2 hours while it steers ->
    the thermostat switches until midnight (the heat demand handed back)."""
    from custom_components.ess_manager import floor_control

    co, _ = await _floor_a(hass, freezer)
    del co._floor_rc_plan                                   # the real plan
    t0 = dt_util.now().replace(minute=0, second=0, microsecond=0)
    co._hp_hourly = [{"datetime": (t0 + timedelta(hours=i)).isoformat(), "temperature": 2.0, "wind_speed": 0.0}
                     for i in range(48)]
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    fl = co.data["heat_pump"]["floor"]
    rc = fl["rc"]
    assert fl["house_ok"] and rc["ok"] and rc["state"] and abs(rc["state"]["tr"] - 20.8) < 0.2
    assert rc["plan"] and len(rc["plan"]["q"]) == 30 and all(0.0 <= q <= A_MODEL["p_max"] + 1e-9 for q in rc["plan"]["q"])
    # 20.8 at 2 degC: heat wanted over the hours (the first may be 0 - the floor is warm from the run)
    assert fl["now"]["plan_kw"] == rc["plan"]["q"][0] and sum(rc["plan"]["q"]) > 10.0

    switch_calls = []
    record_calls(hass, "switch", "turn_on", switch_calls)
    record_calls(hass, "switch", "turn_off", switch_calls)
    monkeypatch.setattr(floor_control, "effective_stage", lambda *a, **k: ("full", []))
    hass.states.async_set("input_boolean.thermostat_demand", "off")
    hass.states.async_set("sensor.indoor", "20.2", {"unit_of_measurement": "°C"})
    for _ in range(119):
        freezer.tick(timedelta(minutes=1))
        await co.async_refresh()
    assert co.floor.stage == "full" and co.data["heat_pump"]["floor"]["rc"]["too_cold_since"]
    for _ in range(3):
        freezer.tick(timedelta(minutes=1))
        await co.async_refresh()
    fl = co.data["heat_pump"]["floor"]
    assert fl["stage"] == "setpoint" and "comfort" in fl["waiting"] and fl["rc"]["fallback_until"]
    assert any(c[1] == "turn_off" and c[2].get("entity_id") == "switch.qube_demand" for c in switch_calls)


async def test_floor_room_model_learned_right_after_a_restart(hass, freezer, monkeypatch):
    """2026.11.70: after a restart the day's house fit comes from the store - the
    floor-and-room model is then learned on its own, not only after midnight;
    once a day (an hour between tries), and without a heat meter it says so."""
    co, _ = await _floor_a(hass, freezer)
    today = dt_util.now().date().isoformat()
    co.hp.thermal_day = today                      # as restored from the store
    co.floor.rc = {}
    fits = []

    def fake_fit(*args):
        fits.append(args)
        return {"ok": True, "params": dict(zip(house_rc.NAMES, house_rc.START)), "n": 120, "check": {"mae_6h_c": 0.07}}

    monkeypatch.setattr(house_rc, "fit", fake_fit)
    orig = co._async_hp_hourly_inputs

    async def with_heat(inp):
        out = await orig(inp)
        return {**out, "heat_th": {1: 1.0}}

    monkeypatch.setattr(co, "_async_hp_hourly_inputs", with_heat)
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    assert len(fits) == 1 and co.floor.rc["ok"] and co.floor.rc["day"] == today
    for _ in range(5):
        freezer.tick(timedelta(minutes=1))
        await co.async_refresh()
    assert len(fits) == 1                          # learned for today: not again

    # no heat meter: not fitted, the reason kept (tried again after an hour)
    co.floor.rc = {}
    monkeypatch.setattr(co, "_async_hp_hourly_inputs", orig)
    freezer.tick(timedelta(minutes=61))
    await co.async_refresh()
    assert co.floor.rc["reason"] == "no_heat_meter" and not co.floor.rc["ok"] and len(fits) == 1


async def test_floor_taking_over_a_heat_demand_that_is_on(hass, freezer, monkeypatch):
    """2026.11.72: full taking over with the heat demand already on (a restart,
    or the thermostat asking) and nothing owed - the demand goes off at once,
    no minimum run held for a run ESS Manager didn't start."""
    from custom_components.ess_manager import floor_control

    co, _ = await _floor_a(hass, freezer)
    co._floor_rc_plan = lambda *a, **k: {"q": [0.0] * 30, "temps": [21.1] * 30}
    hass.states.async_set("sensor.indoor", "21.2", {"unit_of_measurement": "°C"})
    switch_calls = []
    record_calls(hass, "switch", "turn_off", switch_calls)
    monkeypatch.setattr(floor_control, "effective_stage", lambda *a, **k: ("full", []))
    for _ in range(2):
        freezer.tick(timedelta(minutes=1))
        await co.async_refresh()
    assert co.floor.stage == "full"
    assert any(c[2].get("entity_id") == "switch.qube_demand" for c in switch_calls)
    assert co.data["heat_pump"]["floor"]["now"]["would_heat"] is False


async def test_floor_run_goes_on_over_a_restart(hass, freezer, monkeypatch):
    """2026.11.73: the heat owed from before a short break (a restart, an
    update) is kept - a run the restart cut into goes on; from longer ago it
    isn't (and nothing owed still ends a demand found on at once)."""
    from custom_components.ess_manager import floor_control

    co, _ = await _floor_a(hass, freezer)
    monkeypatch.setattr(floor_control, "effective_stage", lambda *a, **k: ("full", []))
    co._floor_rc_plan = lambda *a, **k: {"q": [1.4] * 30, "temps": [20.8] * 30}
    switch_calls = []
    record_calls(hass, "switch", "turn_off", switch_calls)
    now = dt_util.now().timestamp()
    # as restored after a restart: running, 1.5 kWh still owed, last cycle 2 minutes ago
    co.floor.stage = "watch"
    co.floor.ctl = {"on": True, "since": now - 900, "debt": 1.5, "last": now - 120, "hour": int(now // 3600)}
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    now_d = co.data["heat_pump"]["floor"]["now"]
    assert co.floor.stage == "full" and now_d["would_heat"] and now_d["debt_kwh"] > 1.0
    assert not any(c[2].get("entity_id") == "switch.qube_demand" for c in switch_calls)
    # from an hour ago: not kept - with nothing owed the demand goes off
    co.floor.stage = "watch"
    co.floor.ctl = {"on": True, "since": now - 7200, "debt": 1.5, "last": now - 3600, "hour": int(now // 3600) - 1}
    co._floor_rc_plan = lambda *a, **k: {"q": [0.0] * 30, "temps": [21.0] * 30}
    co.floor.rc_plan = None
    hass.states.async_set("sensor.indoor", "21.0", {"unit_of_measurement": "°C"})
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    assert any(c[2].get("entity_id") == "switch.qube_demand" for c in switch_calls)


async def test_floor_hot_water_heat_not_counted_for_the_floor(hass, freezer, monkeypatch):
    """2026.11.75: while the Qube makes hot water (anti-legionella, valve on
    hot water) the measured heat isn't delivered to the floor - the heat owed
    runs on and the demand stays on instead of ending as "delivered"."""
    from custom_components.ess_manager import floor_control

    device, ids = charger_device(hass, "qube_heatpump", [
        ("sensor", "q-status", "status_heatpump", "qube_status"),
        ("sensor", "q-valve", "threeway_valve_status", "qube_valve"),
    ])
    hass.states.async_set(ids["qube_status"], "anti_legionella")
    hass.states.async_set(ids["qube_valve"], "dhw")
    co, _ = await _floor_a(hass, freezer, extra={"floor_qube_device": device})
    monkeypatch.setattr(floor_control, "effective_stage", lambda *a, **k: ("full", []))
    co._floor_rc_plan = lambda *a, **k: {"q": [1.4] * 30, "temps": [20.7] * 30}
    hass.states.async_set("sensor.indoor", "20.7", {"unit_of_measurement": "°C"})
    switch_calls = []
    record_calls(hass, "switch", "turn_off", switch_calls)
    now = dt_util.now().timestamp()
    co.floor.stage = "watch"
    co.floor.ctl = {"on": True, "since": now - 3600, "debt": 0.3, "last": now - 60, "hour": int(now // 3600)}
    for _ in range(15):
        freezer.tick(timedelta(minutes=1))
        await co.async_refresh()
    now_d = co.data["heat_pump"]["floor"]["now"]
    assert now_d["would_heat"] and now_d["debt_kwh"] > 0.3
    assert not any(c[2].get("entity_id") == "switch.qube_demand" for c in switch_calls)


async def test_floor_plan_drives_the_heat_pump_forecast_in_full(hass, freezer):
    """2026.11.76: in Full the heat pump's electricity of the hours the
    floor-and-room plan covers is its planned heat over the COP (the card's
    day totals follow); past the plan, or outside Full, the day model stays."""
    co, _ = await _floor_a(hass, freezer)
    tz = dt_util.get_default_time_zone()
    hour0 = int(dt_util.now().replace(minute=0, second=0, microsecond=0).timestamp())
    co.floor.rc_plan = {"key": [hour0, [21.0] * 30, 0.0], "q": [3.0] * 30, "temps": [21.0] * 30}
    co.hp.house = {"cop": {"c0": 3.0, "c1": 0.0}}
    hourly = [(5.0, 0.0, 0.0)] * 120
    today = dt_util.now().date().isoformat()

    def attr(stage):
        return {"used": True, "floor": {"stage": stage}, "days": [{"date": today, "kwh": 5.0}], "total_kwh": 5.0}

    a = attr("full")
    out = co._hp_total_from_floor([0.2] * 120, a, "separate", hour0, hourly, tz)
    assert out[0] == 1.0 and out[29] == 1.0 and out[30] == 0.2
    assert a["forecast_source"]["kind"] == "floor_plan" and a["days"][0]["kwh"] > 5.0
    a = attr("setpoint")
    assert co._hp_total_from_floor([0.2] * 120, a, "separate", hour0, hourly, tz) == [0.2] * 120
    assert "forecast_source" not in a
    # a plan from an earlier hour isn't used
    co.floor.rc_plan["key"][0] = hour0 - 3600
    assert co._hp_total_from_floor([0.2] * 120, attr("full"), "separate", hour0, hourly, tz) == [0.2] * 120


async def test_floor_day_error_leaves_out_hot_water_and_its_catching_up(hass, freezer, monkeypatch):
    """2026.11.77: the target's own correction counts the room's error only
    outside hot water and the catching up after it (until the room is back
    within 0.2 degC, at most 4 hours)."""
    from custom_components.ess_manager import floor_control

    device, ids = charger_device(hass, "qube_heatpump", [
        ("sensor", "q-status", "status_heatpump", "qube_status"),
        ("sensor", "q-valve", "threeway_valve_status", "qube_valve"),
    ])
    hass.states.async_set(ids["qube_status"], "anti_legionella")
    hass.states.async_set(ids["qube_valve"], "dhw")
    co, _ = await _floor_a(hass, freezer, extra={"floor_qube_device": device})
    monkeypatch.setattr(floor_control, "effective_stage", lambda *a, **k: ("full", []))
    freezer.move_to(dt_util.as_utc(datetime(2026, 11, 11, 13, 0, 30, tzinfo=dt_util.get_default_time_zone())))
    hass.states.async_set("sensor.indoor", "20.5", {"unit_of_measurement": "°C"})
    hass.states.async_set("climate.house", "heat", {"hvac_action": "idle", "temperature": 21.0, "current_temperature": 20.5})
    for _ in range(30):
        freezer.tick(timedelta(minutes=1))
        await co.async_refresh()
    day = co.floor.rc_day
    assert day.get("s", 0.0) == 0.0 and day.get("skip_s", 0.0) >= 25 * 60
    # hot water done, the room still low: still left out
    hass.states.async_set(ids["qube_status"], "standby")
    hass.states.async_set(ids["qube_valve"], "ch")
    for _ in range(10):
        freezer.tick(timedelta(minutes=1))
        await co.async_refresh()
    assert co.floor.rc_day.get("s", 0.0) == 0.0
    # back within 0.2 degC: counted again
    hass.states.async_set("sensor.indoor", "20.9", {"unit_of_measurement": "°C"})
    hass.states.async_set("climate.house", "heat", {"hvac_action": "idle", "temperature": 21.0, "current_temperature": 20.9})
    for _ in range(10):
        freezer.tick(timedelta(minutes=1))
        await co.async_refresh()
    assert co.floor.rc_day.get("s", 0.0) >= 8 * 60 and co.floor.rc_day.get("hw_end") is None


def _full_like_records(start_ts: int, nights: int = 10, per_night: int = 3) -> list[dict]:
    """Running hours as full records them before 2026.12.13: the target power is
    the plan (below the compressor's minimum), so the heat pump looks 35 % off."""
    recs = []
    for n in range(nights):
        for i in range(per_night):
            h = start_ts + n * 86400 + i * 3600
            recs.append({"h": h, "run_s": 3000, "th_kwh": 4.2, "t_sup": 32.0, "t_ret": 28.0, "p_th": 4.2,
                         "t_room": 20.9, "room": 20.9, "sp": 27.0, "p_target": 3.1, "plan_kwh": 3.1})
    return recs


async def test_floor_response_passed_is_kept_in_full(hass, freezer):
    """2026.12.13: in full the response check recomputed over the records failed
    (target = the plan, below the compressor's minimum) once the last return
    setpoint stage hours left the 21 days - floor control fell back to the
    thermostat. Once passed it's kept until the select is set to watch; full
    hours from before it was kept count as passed; full hours get no target."""
    co, _ = await _floor_a(hass, freezer)
    now_ts = dt_util.now().timestamp()
    since = int(now_ts // 3600) * 3600 - 12 * 86400
    co.floor.setpoint_since = since
    co.floor.records = _full_like_records(since + 3600)
    assert floor_control_check(co)["ok"] is False

    # no full hours and nothing kept: the check decides, as before
    await co.async_refresh()
    fl = co.data["heat_pump"]["floor"]
    assert fl["stage"] == "setpoint" and fl["waiting"] == ["response"] and fl["response"]["passed"] is None

    # full hours since the check started (switched by ESS Manager): passed, kept
    co.hp.thermo["ess"] = {str(since + 2 * 86400): 3600}
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    fl = co.data["heat_pump"]["floor"]
    assert fl["stage"] == "full" and fl["response"]["passed"]["source"] == "full_hours"
    assert fl["response"]["ok"] is False                    # the recomputed check still fails - no longer decides

    # kept over a restart, also with the full hours gone
    stored = co.floor.as_store()
    co.floor.restore(stored)
    co.hp.thermo["ess"] = {}
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    assert co.data["heat_pump"]["floor"]["stage"] == "full"

    # an hour in full is recorded without a target: it doesn't count for the check
    n = len(co.floor.records)
    for _ in range(61):
        freezer.tick(timedelta(minutes=1))
        await co.async_refresh()
    new = co.floor.records[n:]
    assert new and all("p_target" not in r for r in new)

    # set to watch: forgotten, the check starts over
    co.floor_mode = "watch"
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    assert co.floor.response_passed is None and co.floor.setpoint_since is None
    co.floor_mode = "full"
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    assert co.data["heat_pump"]["floor"]["stage"] == "setpoint"


def floor_control_check(co):
    from custom_components.ess_manager import floor_control
    return floor_control.response_check(co.floor.records, co.floor.setpoint_since)


async def test_floor_response_passed_by_the_check_itself(hass, freezer):
    """2026.12.13: a check that passes in the return setpoint stage is kept as
    passed - later failing records don't take full away again."""
    co, _ = await _floor_a(hass, freezer)
    now_ts = dt_util.now().timestamp()
    since = int(now_ts // 3600) * 3600 - 12 * 86400
    co.floor.setpoint_since = since
    good = _full_like_records(since + 3600)
    for r in good:
        r["p_target"] = 4.1
    co.floor.records = good
    await co.async_refresh()
    fl = co.data["heat_pump"]["floor"]
    assert fl["stage"] == "full" and fl["response"]["passed"]["source"] == "check"
    co.floor.records = _full_like_records(since + 3600)
    freezer.tick(timedelta(minutes=1))
    await co.async_refresh()
    assert co.data["heat_pump"]["floor"]["stage"] == "full"
