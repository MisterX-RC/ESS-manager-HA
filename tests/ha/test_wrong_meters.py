"""Another sensor than the battery's power, and inverters that weren't chosen (as of 2027.1.0)."""
import pytest
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from custom_components.ess_manager.coordinator import _power_w
from custom_components.ess_manager.inverter_efficiency import InverterEfficiency, night
from custom_components.ess_manager.problems import wrong_unit

from .conftest import base_states
from .test_night_battery import _entry

STORED = {"unit_of_measurement": "kW", "device_class": "energy_storage"}


def issue(hass, entry, kind):
    return ir.async_get(hass).async_get_issue("ess_manager", f"{kind}_{entry.entry_id}")


async def test_the_energy_in_the_battery_in_kw(hass):
    base_states(hass, dt_util.now())
    hass.states.async_set("sensor.stored", "14.79", STORED)
    entry, coordinator = await _entry(hass, {"battery_power_entity": "sensor.stored"})
    coordinator = hass.data["ess_manager"][entry.entry_id]["coordinator"]
    await coordinator.async_refresh()
    assert issue(hass, entry, "not_power").translation_placeholders["entities"] == "sensor.stored (kW, energy_storage)"
    assert _power_w(hass, "sensor.stored") is None and coordinator.last_update_success
    hass.states.async_set("sensor.stored", "unavailable", {**STORED, "restored": True})     # gone since: still the wrong one
    await coordinator.async_refresh()
    assert issue(hass, entry, "not_power") is not None
    for good in ({"unit_of_measurement": "kW"}, {"unit_of_measurement": "kW", "device_class": "power"}, {}):
        hass.states.async_set("sensor.stored", "2", good)
        assert wrong_unit(hass, "sensor.stored") == {} and _power_w(hass, "sensor.stored") == (2000 if good else 2)
    await coordinator.async_refresh()
    assert issue(hass, entry, "not_power") is None


def meters(battery, share=1.0, hours=3, own=0.08):
    """5-minute means: [(battery kW)] for `hours` each, `share` of the inverters chosen."""
    dc = {(i * hours * 12 + n) * 300: kw for i, kw in enumerate(battery) for n in range(hours * 12)}
    return {t: ((kw / 0.93 if kw > 0 else kw * 0.95) + own) * share for t, kw in dc.items()}, dc


def of(*nights):
    m = InverterEfficiency()
    m.use(["a"])
    for i, (ac, dc) in enumerate(nights):
        m.add(i * 86400, (i + 1) * 86400, night(ac, None, dc, lambda t: True))
    return m


@pytest.mark.parametrize("nights, want", [
    ([meters([6, -1.5])], False),
    ([meters([6, -1.5, -0.3, -0.25], own=0.25)], False),                # the own usage of three: odd, but not at a charge or sale
    ([meters([6, -3], 1 / 3)], True),                                   # one of three inverters
    ([meters([6, -1.5, -1.5, -1.5], 1 / 3)], True),                     # a short charge, the rest of the night the house
    ([({t: -v for t, v in meters([3])[0].items()}, meters([3])[1])], True),     # a direction is reversed
    ([(meters([3])[0], {t: 14.8 for t in meters([3])[1]})], True),      # the energy in the battery
    ([meters([6], 1 / 3), meters([6])], False),                         # repaired
    ([meters([6], 1 / 3), meters([-0.4])], True),                       # a night that says nothing
    ([meters([6], 1 / 3, hours=1)], False),                             # too short: its ends aren't steady
])
def test_the_meters_around_the_inverter(nights, want):
    assert of(*nights).mismatch() is want


def test_nights_from_before():
    m = of(meters([6], 1 / 3))
    for r in m.nights.values():
        del r["high_odd"]
    assert m.mismatch() is False and InverterEfficiency().mismatch() is False


async def test_the_notice(hass):
    base_states(hass, dt_util.now())
    for s in ("in", "out", "battery"):
        hass.states.async_set(f"sensor.{s}", "100", {"unit_of_measurement": "W", "device_class": "power"})
    entry, coordinator = await _entry(hass, {"battery_power_entity": "sensor.battery", "inverter_ac_in_entities": ["sensor.in"], "inverter_ac_out_entities": ["sensor.out"]})
    coordinator = hass.data["ess_manager"][entry.entry_id]["coordinator"]
    await coordinator.async_refresh()
    assert issue(hass, entry, "inverter_mismatch") is None
    coordinator.inverter_efficiency.nights = of(meters([6], 1 / 3)).nights
    await coordinator.async_refresh()
    assert issue(hass, entry, "inverter_mismatch").translation_placeholders["entities"] == "sensor.in, sensor.out, sensor.battery"
    hass.config_entries.async_update_entry(entry, options={**entry.options, "inverter_ac_in_entities": ["sensor.in", "sensor.battery"]})
    await hass.async_block_till_done()
    coordinator = hass.data["ess_manager"][entry.entry_id]["coordinator"]
    await coordinator.async_refresh()
    await coordinator.async_refresh()
    assert issue(hass, entry, "inverter_mismatch") is None
