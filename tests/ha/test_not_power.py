"""A sensor chosen as a power that measures something else (as of 2026.12.43)."""
import pytest
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from custom_components.ess_manager.coordinator import _power_w
from custom_components.ess_manager.units import power_factor

from .conftest import base_states
from .test_flow_and_store import _entry, _options_flow

KWH = {"unit_of_measurement": "kWh", "device_class": "energy_storage"}


@pytest.mark.parametrize("unit,want", [("W", 1), ("kW", 1000), ("MW", 1e6), ("mW", 0.001), (" watt", 1), ("KW", 1000), ("VA", 1), (None, 1), ("", 1),
                                       ("kWh", None), ("Wh", None), ("%", None), ("V", None), ("A", None), ("°C", None)])
def test_units(unit, want):
    assert power_factor(unit) == want


async def test_read_in_watts(hass):
    for value, unit, want in (("5.2", "kW", 5200.0), ("-300", "W", -300.0), ("12", None, 12.0), ("14.79", "kWh", None), ("unavailable", "W", None), ("0", "kW", 0.0)):
        hass.states.async_set("sensor.p", value, {"unit_of_measurement": unit} if unit else {})
        assert _power_w(hass, "sensor.p") == want
    assert _power_w(hass, None) is None and _power_w(hass, "sensor.none") is None


async def test_configure_refuses_it(hass):
    base_states(hass, dt_util.now())
    entry = await _entry(hass)
    hass.states.async_set("sensor.stored", "14.79", KWH)
    hass.states.async_set("sensor.power", "10", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.away", "unavailable", {})
    flow = await _options_flow(hass, entry)
    res = await flow.async_step_system({"battery_power_entity": "sensor.stored", "grid_power_entity": "sensor.power", "inverter_ac_in_entities": ["sensor.power", "sensor.stored"]})
    assert res["step_id"] == "system" and res["errors"] == {"battery_power_entity": "not_power", "inverter_ac_in_entities": "not_power"}
    for good in ("sensor.power", "sensor.away", "sensor.not_there_yet"):
        flow = await _options_flow(hass, entry)
        assert (await flow.async_step_system({"battery_power_entity": good}))["step_id"] != "system"
    res = await flow.async_step_grid_use({"battery_power_entity": "sensor.stored"})
    assert res["step_id"] == "grid_use" and res["errors"] == {"battery_power_entity": "not_power"}


async def test_already_picked(hass):
    """The battery charges fine; the energy in it is no reason to say it doesn't."""
    base_states(hass, dt_util.now())
    hass.states.async_set("sensor.stored", "14.79", KWH)
    entry = await _entry(hass, {"battery_power_entity": "sensor.stored", "ev_enabled": False, "ev_power_entity": "sensor.stored"})
    coordinator = hass.data["ess_manager"][entry.entry_id]["coordinator"]
    await coordinator.async_refresh()
    issue = ir.async_get(hass).async_get_issue("ess_manager", f"not_power_{entry.entry_id}")
    assert issue is not None and issue.translation_placeholders["entities"] == "sensor.stored (kWh)"
    assert "not_power" in coordinator.data["problems"] and coordinator.last_update_success
    conf = {**entry.data, **entry.options}
    assert coordinator._follow_observation(conf, coordinator.control_settings(), 7000.0)["battery_w"] is None
    hass.states.async_set("sensor.stored", "5000", {"unit_of_measurement": "W"})
    await coordinator.async_refresh()
    assert ir.async_get(hass).async_get_issue("ess_manager", f"not_power_{entry.entry_id}") is None


async def test_no_capacity_test_with_it(hass):
    base_states(hass, dt_util.now())
    hass.states.async_set("sensor.stored", "14.79", KWH)
    entry = await _entry(hass)
    coordinator = hass.data["ess_manager"][entry.entry_id]["coordinator"]
    conf = {"low_cell_voltage_entity": "sensor.cell", "battery_power_entity": "sensor.stored"}
    assert coordinator._ctest_missing(conf) == "power"
    hass.states.async_set("sensor.stored", "0", {"unit_of_measurement": "W"})
    assert coordinator._ctest_missing(conf) != "power"
