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
