from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .conftest import BASE_DATA, base_states


async def test_setup(hass):
    base_states(hass, dt_util.now())
    entry = MockConfigEntry(domain="ess_manager", version=2, title="Thuis", data=dict(BASE_DATA))
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = hass.data["ess_manager"][entry.entry_id]["coordinator"]
    assert coordinator.last_update_success, coordinator.last_exception


async def test_spike_minimum_soc_seeded_from_minimum_soc(hass):
    """The Spike minimum SOC (2026.12.1) starts at the (deficit) minimum SOC,
    so nothing changes until it's set lower; the spike plan sizes its sale
    on it."""
    base_states(hass, dt_util.now())
    entry = MockConfigEntry(domain="ess_manager", version=2, title="Thuis", data=dict(BASE_DATA))
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = hass.data["ess_manager"][entry.entry_id]["coordinator"]
    spike_min = coordinator._numbers["spike_min_soc_percent"]
    assert spike_min.native_value == coordinator.get_number("min_soc_percent")
    await spike_min.async_set_native_value(5.0)
    await hass.async_block_till_done()
    assert coordinator.get_number("spike_min_soc_percent") == 5.0
    assert coordinator.last_update_success, coordinator.last_exception


async def test_balance_hold_after_a_charge_to_full(hass):
    """(2026.12.2) A charge ending with the battery full, followed straight by
    the house from the grid: that stretch holds the battery full with the
    charge setpoint on (balancing for free), and ends with the stretch."""
    from custom_components.ess_manager import control

    base_states(hass, dt_util.now())
    entry = MockConfigEntry(domain="ess_manager", version=2, title="Thuis", data=dict(BASE_DATA))
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    co = hass.data["ess_manager"][entry.entry_id]["coordinator"]
    step = co._balance_hold_step
    co._last_plan_action = None
    assert step("Actief", control.ACTION_CHARGE, 100.0, 7000, 7.0) == ("Actief", control.ACTION_CHARGE)
    # the charge ends full, the house from the grid follows: held full
    assert step("House from grid", control.ACTION_GRID_USE, 100.0, 7000, 7.0) == ("Actief", control.ACTION_CHARGE)
    # stays a hold for the whole stretch, also when the SOC dips a little
    assert step("House from grid", control.ACTION_GRID_USE, 99.0, 7000, 7.0)[1] == control.ACTION_CHARGE
    # the stretch ends: back to the plan, never longer
    assert step("Standby", control.ACTION_IDLE, 99.0, 0, 7.0) == ("Standby", control.ACTION_IDLE)
    assert step("House from grid", control.ACTION_GRID_USE, 99.0, 0, 7.0) == ("House from grid", control.ACTION_GRID_USE)
    # a charge that doesn't end full: no hold
    co._last_plan_action = None
    step("Actief", control.ACTION_CHARGE, 90.0, 7000, 7.0)
    assert step("House from grid", control.ACTION_GRID_USE, 90.0, 7000, 7.0)[1] == control.ACTION_GRID_USE
    # without a charge before it: no hold, even with a full battery
    co._last_plan_action = None
    step("Standby", control.ACTION_IDLE, 100.0, 0, 7.0)
    assert step("House from grid", control.ACTION_GRID_USE, 100.0, 0, 7.0)[1] == control.ACTION_GRID_USE
