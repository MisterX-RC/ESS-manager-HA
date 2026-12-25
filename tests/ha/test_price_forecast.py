"""The price forecast after the known prices (as of 2026.12.16): the line to
the price sensor's prices, the attribute for the price card, the limits of the
plans, and a sensor that fails or is too old."""
from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.util import dt as dt_util

from custom_components.ess_manager.const import CONF_PRICE_FORECAST_ENTITY

from .conftest import base_states
from .test_price_reload import _entry

COLUMNS = ["time_local", "known_market_price", "forecast_p10", "forecast_p50", "forecast_p90", "time_utc"]


def market(q: int) -> float:
    """The bare market price of a quarter of the day."""
    return 0.08 if q // 4 < 6 else 0.16


def feed(now: datetime, known_days: int, expected: float, made: datetime | None = None) -> dict:
    """What a forecast source gives: real market prices first, then expected ones."""
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    rows = []
    for i in range(5 * 96):
        t = midnight + timedelta(minutes=15 * i)
        known = market(i % 96) if i < known_days * 96 else None
        e = None if known is not None else expected
        rows.append([t.strftime("%Y-%m-%d %H:%M"), known, None if e is None else e - 0.03, e,
                     None if e is None else e + 0.05, dt_util.as_utc(t).isoformat()])
    return {"columns": COLUMNS, "rows": rows, "forecast_made_at_utc": (made or now - timedelta(hours=5)).isoformat()}


def price_sensor(factor: float, tomorrow: bool) -> dict:
    day = [round(market(q) * factor, 5) for q in range(96)]
    return {"today": day, "tomorrow": list(day) if tomorrow else [], "unit_of_measurement": "EUR/kWh"}


async def _start(hass, freezer, hour=9, factor=1.0, tomorrow=False, expected=0.05, known_days=1, **extra):
    now = datetime(2026, 11, 24, hour, 0, tzinfo=dt_util.get_default_time_zone())
    freezer.move_to(dt_util.as_utc(now))
    base_states(hass, dt_util.now())
    hass.states.async_set("sensor.price", "0.16", price_sensor(factor, tomorrow))
    if expected is not None:
        hass.states.async_set("sensor.price_forecast", "ok", feed(now, known_days, expected))
    entry, co = await _entry(hass, **{CONF_PRICE_FORECAST_ENTITY: "sensor.price_forecast", **extra})
    await hass.async_block_till_done()
    return now, entry, co


async def test_bare_prices_and_three_days(hass, freezer):
    _, _, co = await _start(hass, freezer)
    fc = co.data["price_forecast"]
    assert fc["status"] == "ready" and abs(fc["line"]["a"] - 1) < 1e-3
    assert len(co.data["all_price"]) == 96 and len(fc["price"]) == 192          # to the end of the third day
    # joined to the last known hour, then towards the forecast itself
    assert abs(fc["price"][0] - 0.16) < 1e-3 and abs(fc["price"][-1] - 0.05) < 0.01
    assert fc["low"][5] < fc["price"][5] < fc["high"][5]
    # once tomorrow's real prices are in, only the third day is a forecast
    hass.states.async_set("sensor.price", "0.16", price_sensor(1.0, True))
    await co.async_refresh()
    assert len(co.data["all_price"]) == 192 and len(co.data["price_forecast"]["price"]) == 96


async def test_price_sensor_incl_vat_is_the_same_price(hass, freezer):
    _, _, co = await _start(hass, freezer, factor=1.21)
    fc = co.data["price_forecast"]
    assert abs(fc["line"]["a"] - 1.21) < 1e-3
    assert abs(fc["price"][-1] - 0.05 * 1.21) < 0.012                           # as the price sensor would give it


async def test_other_prices_are_not_used(hass, freezer):
    now, _, co = await _start(hass, freezer)
    other = price_sensor(1.0, False)
    other["today"] = [round(0.1 + 0.07 * ((q * 7) % 11) / 11, 4) for q in range(96)]
    hass.states.async_set("sensor.price", "0.16", other)
    await co.async_refresh()
    assert co.data["price_forecast"]["status"] == "mismatch" and co.data["price_forecast"]["price"] == []
    assert co._later_buy == [] and co.data["price_reference"]["source"] == "week"


async def test_real_prices_of_the_source_before_the_sensor_has_them(hass, freezer):
    _, _, co = await _start(hass, freezer, hour=14, known_days=2)
    fc = co.data["price_forecast"]
    assert abs(fc["price"][0] - 0.08) < 1e-3 and fc["low"][0] is None            # tomorrow: the source's real price
    assert fc["low"][96] is not None                                            # the day after: expected


async def test_reference_from_the_forecast_and_fallback(hass, freezer):
    now, _, co = await _start(hass, freezer, expected=0.05)
    ref = co.data["price_reference"]
    assert ref["source"] == "forecast" and ref["price"] < 0.12
    # a failed fetch: the last forecast is kept
    hass.states.async_set("sensor.price_forecast", "unknown", {})
    await co.async_refresh()
    assert co.data["price_forecast"]["status"] == "ready"
    # but not when it's too old
    old = feed(now, 1, 0.05, made=now - timedelta(hours=40))
    hass.states.async_set("sensor.price_forecast", "ok", old)
    await co.async_refresh()
    assert co.data["price_forecast"]["status"] == "too_old" and co.data["price_reference"]["source"] == "week"


async def test_kept_for_a_later_check_and_restored(hass, freezer):
    now, entry, co = await _start(hass, freezer)
    assert len(co.price_forecast.runs) == 1
    run = next(iter(co.price_forecast.runs.values()))
    assert len(run["hours"]) == 96 and run["hours"][0] == [0.05, 0.02, 0.1]
    # the same forecast later, with real prices in it: the first sight stays
    hass.states.async_set("sensor.price_forecast", "ok", feed(now, 2, 0.05))
    await co.async_refresh()
    assert len(next(iter(co.price_forecast.runs.values()))["hours"]) == 96
    await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    co = hass.data["ess_manager"][entry.entry_id]["coordinator"]
    assert len(co.price_forecast.runs) == 1 and co.price_forecast.line


async def test_without_the_sensor_nothing_changes(hass, freezer):
    _, _, co = await _start(hass, freezer, expected=None, **{CONF_PRICE_FORECAST_ENTITY: None})
    assert co.data["price_forecast"] is None and co.data["price_reference"]["source"] == "week"
