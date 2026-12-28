"""The status card's settings screen: the entities it lists (as of 2026.12.24)."""
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .conftest import BASE_DATA, base_states


def _settings(hass):
    state = next(s for s in hass.states.async_all("sensor") if "card_entities" in s.attributes)
    return state.attributes["card_entities"]["settings"]


async def test_settings_on_the_card(hass, freezer):
    base_states(hass, dt_util.now())
    entry = MockConfigEntry(domain="ess_manager", version=2, title="Thuis", data=dict(
        BASE_DATA, enable_spike_plan=False, enable_negative_price_plan=True, enable_full_charge_plan=False))
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    co = hass.data["ess_manager"][entry.entry_id]["coordinator"]
    await co.async_refresh()
    await hass.async_block_till_done()
    found = _settings(hass)
    # of a plan that's off, and the heat pump's: not there
    assert "negative_price_threshold" in found and "min_soc_percent" in found
    assert not {"spike_margin", "spike_min_soc_percent", "full_charge_interval_days", "hp_day_temperature", "floor_max_return"} & set(found)
    assert found["automatic_safety_buffer"].startswith("switch.")
    # every one of them can be set from the card
    for key, entity_id in found.items():
        assert hass.states.get(entity_id) is not None, key
    await hass.services.async_call("number", "set_value", {"entity_id": found["min_soc_percent"], "value": 33}, blocking=True)
    assert co._numbers["min_soc_percent"].native_value == 33
    # a renamed entity is still found
    er.async_get(hass).async_update_entity(found["reserve_hours"], new_entity_id="number.mijn_reserve")
    await hass.async_block_till_done()
    await co.async_refresh()
    await hass.async_block_till_done()
    assert _settings(hass)["reserve_hours"] == "number.mijn_reserve"
