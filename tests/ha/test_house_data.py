"""2026.11.67: the house's own hourly data in the diagnostics."""
from datetime import timedelta

from homeassistant.core import SupportsResponse
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ess_manager.diagnostics import async_get_config_entry_diagnostics

from .conftest import BASE_DATA, base_states
from .test_heatpump import HP_DATA, _thermostat_history


async def _setup(hass, monkeypatch, five_min=None):
    from custom_components.ess_manager import coordinator as coord
    from custom_components.ess_manager import diagnostics as diag
    from custom_components.ess_manager import heatpump_house

    now = dt_util.now()
    base_states(hass, now)
    hass.states.async_set("sensor.qube_heat", "100", {"unit_of_measurement": "kWh", "state_class": "total_increasing"})
    hass.states.async_set("sensor.outdoor", "5", {"unit_of_measurement": "°C"})
    hass.states.async_set("sensor.indoor", "21.0", {"unit_of_measurement": "°C"})
    hass.states.async_set("climate.house", "heat", {"hvac_action": "idle", "temperature": 21.0, "current_temperature": 21.0})
    first = int((dt_util.start_of_local_day(now) - timedelta(days=60)).timestamp())
    last = int(now.timestamp()) // 3600 * 3600
    hours = range(first, last + 3600, 3600)

    async def sums(hass_, ids, start, end):
        return {"sensor.qube_heat": {h: 100.0 + 0.4 * i for i, h in enumerate(hours)}} if "sensor.qube_heat" in ids else {}

    async def means(hass_, ids, start, end, field="mean"):
        out = {}
        if "sensor.indoor" in ids:
            out["sensor.indoor"] = {h: 21.0 + (0.2 if field == "max" else -0.2 if field == "min" else 0.0) for h in hours}
        if "sensor.outdoor" in ids and field == "mean":
            out["sensor.outdoor"] = {h: 4.0 for h in hours}
        return out

    async def history(hass_, entity_id, start, end):
        return _thermostat_history(start, end) if entity_id == "climate.house" else []

    monkeypatch.setattr(coord, "async_fetch_hourly_sums", sums)
    monkeypatch.setattr(coord, "async_fetch_hourly_means", means)
    monkeypatch.setattr(coord, "async_fetch_state_changes", history)
    monkeypatch.setattr(diag, "async_fetch_hourly_means", means)
    if five_min is not None:
        monkeypatch.setattr(diag, "async_fetch_5min_means", five_min)
    monkeypatch.setattr(heatpump_house, "learn", lambda *a, **k: {"cop": None, "cop_check": None, "model": None, "review": None})

    async def forecasts(call):
        return {"weather.home": {"forecast": []}}

    hass.services.async_register("weather", "get_forecasts", forecasts, supports_response=SupportsResponse.ONLY)
    entry = MockConfigEntry(domain="ess_manager", version=2, title="Thuis", data={**BASE_DATA, **HP_DATA})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry, now


async def test_house_data_in_the_diagnostics(hass, monkeypatch):
    async def five(hass_, ids, start, end):
        t = int(start.timestamp()) // 300 * 300 + 300
        return {"sensor.indoor": {t + 300 * i: 20.95 for i in range(12)}}

    entry, now = await _setup(hass, monkeypatch, five)
    coordinator = hass.data["ess_manager"][entry.entry_id]["coordinator"]
    diag = await async_get_config_entry_diagnostics(hass, entry)
    house = diag["house_data"]
    assert house["errors"] == {} and house["indoor_entity"] == "sensor.indoor"
    assert house["source"] == ("last_fit" if coordinator._hp_house_data else "read_now")
    hourly = house["hourly"]
    assert hourly["step"] == 3600 and hourly["n"] in (60 * 24 - 1, 60 * 24, 60 * 24 + 1)  # DST
    series = hourly["series"]
    assert {"indoor", "outdoor", "hp_el", "heat_el", "wanted", "thermostat_on_s"} <= set(series)
    assert all(len(v) == hourly["n"] for v in series.values())
    assert series["indoor"][-1] == 21.0 and series["outdoor"][5] == 4.0 and abs(series["heat_el"][10] - 0.4) < 1e-9
    assert "sun" in hourly["missing"]          # no solar in the Energy dashboard here
    # the room per hour up to now, with its lowest and highest value
    ind = house["indoor_hourly"]
    assert ind["n"] > hourly["n"] and ind["series"]["min"][3] == 20.8 and ind["series"]["max"][3] == 21.2
    # per 5 minutes
    assert house["indoor_5min"]["step"] == 300 and sum(1 for v in house["indoor_5min"]["series"]["mean"] if v) == 12
    assert house["floor"]["keys"][0] == "h"


async def test_house_data_part_that_cant_be_read(hass, monkeypatch):
    async def broken(hass_, ids, start, end):
        raise RuntimeError("no short-term statistics")

    entry, now = await _setup(hass, monkeypatch, broken)
    diag = await async_get_config_entry_diagnostics(hass, entry)
    house = diag["house_data"]
    assert "no short-term statistics" in house["errors"]["indoor_5min"]
    assert house["hourly"]["series"]["indoor"] and house["indoor_hourly"]["series"]["mean"]


async def test_house_data_after_a_restart_without_fit(hass, monkeypatch):
    """The day's house fit came from the store (no fit since the start): the
    series are read for the diagnostics, nothing is learned."""
    entry, now = await _setup(hass, monkeypatch)
    coordinator = hass.data["ess_manager"][entry.entry_id]["coordinator"]
    coordinator._hp_house_data = None
    day_before = coordinator.hp.thermal_day
    diag = await async_get_config_entry_diagnostics(hass, entry)
    house = diag["house_data"]
    assert house["source"] == "read_now" and house["errors"] == {}
    assert house["hourly"]["series"]["indoor"][-1] == 21.0 and house["hourly"]["series"]["wanted"]
    assert coordinator._hp_house_data is None and coordinator.hp.thermal_day == day_before


async def test_no_house_data_without_heat_pump(hass):
    now = dt_util.now()
    base_states(hass, now)
    entry = MockConfigEntry(domain="ess_manager", version=2, title="Thuis", data=dict(BASE_DATA))
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert "house_data" not in diag
