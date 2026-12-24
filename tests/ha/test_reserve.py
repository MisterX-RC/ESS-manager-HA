"""The emergency reserve and the base load (as of 2026.12.14)."""
from datetime import datetime, timedelta

from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .conftest import BASE_DATA, base_states


async def _setup(hass, monkeypatch, sums=None, **data):
    from custom_components.ess_manager import coordinator as coord

    if sums:
        monkeypatch.setattr(coord, "async_fetch_hourly_sums", sums)
    base_states(hass, dt_util.now())
    entry = MockConfigEntry(domain="ess_manager", version=2, title="Thuis", data=dict(BASE_DATA, **data))
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return hass.data["ess_manager"][entry.entry_id]["coordinator"]


async def _sums(hass_, entity_ids, start, end):
    # 0.4 kWh an hour at night, 1.2 during the day
    a = int(start.timestamp()) // 3600 * 3600
    b = int(end.timestamp()) // 3600 * 3600
    series, total = {}, 1000.0
    for h in range(a, b + 1, 3600):
        hour = dt_util.as_local(dt_util.utc_from_timestamp(h - 3600)).hour
        total += 0.4 if hour < 6 else 1.2
        series[h] = round(total, 3)
    return {e: dict(series) for e in entity_ids if e == "sensor.house"}


async def test_base_load_and_reserve(hass, freezer, monkeypatch):
    tz = dt_util.get_default_time_zone()
    freezer.move_to(dt_util.as_utc(datetime(2026, 12, 1, 17, 0, 30, tzinfo=tz)))
    co = await _setup(hass, monkeypatch, _sums)
    assert co.last_update_success, co.last_exception
    r = co.data["reserve"]
    assert r["hours"] == 12 and r["base_load_kw"] == 0.4 and r["base_load_now_kw"] == 0.4
    assert r["reserve_kwh"] == 4.8 and len(r["floor_120h"]) == len(co.data["battery_forecast"])
    state = next(s for s in hass.states.async_all("sensor") if s.entity_id.endswith("_base_load"))
    assert float(state.state) == 0.4
    assert state.attributes["reserve_kwh"] == 4.8 and state.attributes["extra_kw"] == 0.0
    # 0 hours: off, the sensor keeps the base load
    number = co._numbers["reserve_hours"]
    assert number.native_value == 12
    await number.async_set_native_value(0)
    await hass.async_block_till_done()
    assert co.data["reserve"]["reserve_kwh"] == 0 and max(co.data["reserve"]["floor_120h"]) == 0
    assert co.data["reserve"]["base_load_kw"] == 0.4 and co.data["reserve"]["refill_until"] is None


async def test_refill_time_does_not_move(hass, freezer, monkeypatch):
    tz = dt_util.get_default_time_zone()
    freezer.move_to(dt_util.as_utc(datetime(2026, 12, 1, 17, 0, 30, tzinfo=tz)))
    co = await _setup(hass, monkeypatch, _sums)
    soc = BASE_DATA["battery_soc_entity"]
    hass.states.async_set(soc, "6", hass.states.get(soc).attributes)
    await co.async_refresh()
    until = co.data["reserve"]["refill_until"]
    assert until is not None and until.startswith("2026-12-02T05:00")
    freezer.tick(timedelta(hours=2))
    base_states(hass, dt_util.now())
    hass.states.async_set(soc, "7", hass.states.get(soc).attributes)
    await co.async_refresh()
    assert co.data["reserve"]["refill_until"] == until
    # stored, so a restart doesn't start it again
    assert dt_util.as_local(dt_util.utc_from_timestamp(co._reserve_refill["until"])).isoformat() == until
    hass.states.async_set(soc, "50", hass.states.get(soc).attributes)
    await co.async_refresh()
    assert co.data["reserve"]["refill_until"] is None


async def test_no_base_load_yet(hass, monkeypatch):
    co = await _setup(hass, monkeypatch)
    assert co.data["reserve"]["reserve_kwh"] == 0 and co.data["reserve"]["base_load_kw"] is None
    state = next(s for s in hass.states.async_all("sensor") if s.entity_id.endswith("_base_load"))
    assert state.state == "unknown"


def test_store_from_before_checks_again():
    """A store from before 2026.12.14 has no base load: the forecast check
    runs again the same day instead of tomorrow; with one it doesn't."""
    from custom_components.ess_manager.accuracy_runtime import AccuracyRuntime

    acc = AccuracyRuntime()
    acc.refreshed_day = "2026-12-01"
    old = acc.as_store()
    old.pop("base_load")
    acc.restore(old)
    assert acc.needs_refresh("2026-12-01", 1e9)
    acc.refreshed_day = "2026-12-01"
    acc.restore(acc.as_store())
    assert not acc.needs_refresh("2026-12-01", 1e9)


def test_below_minimum_per_hour():
    """The problem notice's floor can differ per hour."""
    from custom_components.ess_manager.problems import below_minimum

    level = [8.0, 7.0, 6.0, 5.0, 4.0]
    assert below_minimum(level, [1.0] * 5, 5, 0.3) is None
    assert below_minimum(level, [1.0, 1.0, 1.0, 6.0, 6.0], 5, 0.3) == (3, 5.0)
    assert below_minimum(level, 4.5, 5, 0.3) == (4, 4.0)
