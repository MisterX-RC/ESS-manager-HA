"""2026.11.69: the heat pump of floor control per 5 minutes in the diagnostics."""
from datetime import datetime, timedelta

from homeassistant.core import SupportsResponse
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ess_manager.diagnostics import async_get_config_entry_diagnostics

from .conftest import BASE_DATA, base_states, charger_device
from .test_floor import FLOOR_DATA
from .test_heatpump import HP_DATA


async def _setup(hass, monkeypatch, stats=None, lists=None, data=None):
    from custom_components.ess_manager import diagnostics as diag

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
    if stats is not None:
        monkeypatch.setattr(diag, "async_fetch_5min_stats", stats)
    if lists is not None:
        monkeypatch.setattr(diag, "async_fetch_state_lists", lists)

    async def forecasts(call):
        return {"weather.home": {"forecast": []}}

    hass.services.async_register("weather", "get_forecasts", forecasts, supports_response=SupportsResponse.ONLY)
    entry = MockConfigEntry(domain="ess_manager", version=2, title="Thuis",
                            data=data or {**BASE_DATA, **HP_DATA, **FLOOR_DATA, "floor_qube_device": device})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry, ids


async def test_heat_pump_per_5_minutes(hass, monkeypatch):
    seen = {}

    async def stats(hass_, ids, start, end, fields=("mean", "min", "max")):
        seen["stats"] = set(ids)
        t = int(start.timestamp()) // 300 * 300 + 300
        return {"sensor.qube_return": {"mean": {t: 27.0, t + 300: 27.4}, "min": {t: 26.9}, "max": {t: 27.6}},
                "sensor.qube_power": {"mean": {t: 3.8}, "min": {}, "max": {t: 4.1}}}

    async def lists(hass_, ids, start, end):
        seen["lists"] = set(ids)
        t = start.timestamp()
        return {i: [(t + 60, "on"), (t + 1800, "off")] for i in ids}

    entry, ids = await _setup(hass, monkeypatch, stats, lists)
    diag = await async_get_config_entry_diagnostics(hass, entry)
    hp = diag["heat_pump_5min"]
    assert hp["errors"] == {} and hp["days"] == 10
    assert seen["stats"] == {"sensor.qube_supply", "sensor.qube_return", "sensor.qube_power", "sensor.qube_pump"}
    s = hp["stats"]
    assert s["step"] == 300 and s["series"]["t_ret_mean"][1:3] == [27.0, 27.4] and s["series"]["p_th_max"][1] == 4.1
    assert "t_sup_mean" in s["missing"] and "p_th_min" in s["missing"]
    # the switches and the Qube's status and valve
    assert seen["lists"] == {"number.qube_return_sp", "switch.qube_demand", "input_boolean.thermostat_demand",
                             ids["qube_status"], ids["qube_valve"]}
    assert set(hp["states"]) == {"return_setpoint", "demand", "thermostat_helper", "qube_status", "valve"}
    assert hp["states"]["demand"][1][1] == "off" and hp["entities"]["qube_status"] == ids["qube_status"]


async def test_heat_pump_5min_part_that_cant_be_read(hass, monkeypatch):
    async def broken(*a, **k):
        raise RuntimeError("no short-term statistics")

    entry, ids = await _setup(hass, monkeypatch, stats=broken)
    hp = (await async_get_config_entry_diagnostics(hass, entry))["heat_pump_5min"]
    assert "no short-term statistics" in hp["errors"]["stats"] and "states" in hp


async def test_no_heat_pump_5min_without_floor_control(hass, monkeypatch):
    entry, ids = await _setup(hass, monkeypatch, data={**BASE_DATA, **HP_DATA})
    assert "heat_pump_5min" not in await async_get_config_entry_diagnostics(hass, entry)
