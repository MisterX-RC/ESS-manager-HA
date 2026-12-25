"""The price forecast after the known prices (as of 2026.12.16): the line to
the price sensor's prices, the attribute for the price card, the limits of the
plans, fetching it (at most once an hour) and a source that fails."""
from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from custom_components.ess_manager import coordinator
from custom_components.ess_manager.const import CONF_PRICE_FORECAST
from custom_components.ess_manager.price_source import URL

from .conftest import base_states
from .test_price_reload import _entry, _minutes, _price_integration, _record_reloads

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


def answer(aioclient_mock, table: dict | None) -> None:
    """What the source gives from now on; None: it fails."""
    aioclient_mock.clear_requests()
    if table is None:
        aioclient_mock.post(URL, status=503)
    else:
        aioclient_mock.post(URL, json={"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": table}})


async def _later(hass, freezer, co, minutes: int) -> None:
    """A cycle that much later, the fetch it starts, and the cycle after it."""
    freezer.tick(timedelta(minutes=minutes))
    await co.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    await co.async_refresh()


async def _start(hass, freezer, mock, hour=9, factor=1.0, tomorrow=False, expected=0.05, known_days=1, source="jeroen"):
    now = datetime(2026, 11, 24, hour, 0, tzinfo=dt_util.get_default_time_zone())
    freezer.move_to(dt_util.as_utc(now))
    base_states(hass, dt_util.now())
    hass.states.async_set("sensor.price", "0.16", price_sensor(factor, tomorrow))
    answer(mock, feed(now, known_days, expected))
    entry, co = await _entry(hass, **{CONF_PRICE_FORECAST: source})
    await hass.async_block_till_done(wait_background_tasks=True)
    await co.async_refresh()
    return now, entry, co


async def test_bare_prices_and_three_days(hass, freezer, aioclient_mock):
    _, _, co = await _start(hass, freezer, aioclient_mock)
    fc = co.data["price_forecast"]
    assert fc["status"] == "ready" and abs(fc["line"]["a"] - 1) < 1e-3 and fc["source"] == "jeroen.nl"
    assert len(co.data["all_price"]) == 96 and len(fc["price"]) == 192          # to the end of the third day
    # joined to the last known hour, then towards the forecast itself
    assert abs(fc["price"][0] - 0.16) < 1e-3 and abs(fc["price"][-1] - 0.05) < 0.01
    assert fc["low"][5] < fc["price"][5] < fc["high"][5]
    # once tomorrow's real prices are in, only the third day is a forecast
    hass.states.async_set("sensor.price", "0.16", price_sensor(1.0, True))
    await co.async_refresh()
    assert len(co.data["all_price"]) == 192 and len(co.data["price_forecast"]["price"]) == 96


async def test_price_sensor_incl_vat_is_the_same_price(hass, freezer, aioclient_mock):
    _, _, co = await _start(hass, freezer, aioclient_mock, factor=1.21)
    fc = co.data["price_forecast"]
    assert abs(fc["line"]["a"] - 1.21) < 1e-3
    assert abs(fc["price"][-1] - 0.05 * 1.21) < 0.012                           # as the price sensor would give it


async def test_other_prices_are_not_used(hass, freezer, aioclient_mock):
    now, _, co = await _start(hass, freezer, aioclient_mock)
    other = price_sensor(1.0, False)
    other["today"] = [round(0.1 + 0.07 * ((q * 7) % 11) / 11, 4) for q in range(96)]
    hass.states.async_set("sensor.price", "0.16", other)
    await co.async_refresh()
    assert co.data["price_forecast"]["status"] == "mismatch" and co.data["price_forecast"]["price"] == []
    assert co._later_buy == [] and co.data["price_reference"]["source"] == "week"


async def test_reserve_for_tomorrow_until_the_sensor_has_it(hass, freezer, aioclient_mock):
    _, _, co = await _start(hass, freezer, aioclient_mock, hour=14, factor=1.21, known_days=2)
    src = co.data["price_source"]
    assert src["source"] == "sensor" and src["tomorrow_source"] == "reserve" and src["reserve"] == ["tomorrow"]
    assert len(co.data["all_price"]) == 192 and abs(co.data["all_price"][96] - 0.08 * 1.21) < 1e-3   # as the sensor would give it
    fc = co.data["price_forecast"]
    assert len(fc["price"]) == 96 and fc["low"][0] is not None                   # the day after: expected
    assert co.price_forecast.line["n"] == 96                                     # the line only from the sensor's own prices
    assert len(co.price_cache.days) == 1                                         # and not kept as the sensor's
    hass.states.async_set("sensor.price", "0.16", price_sensor(1.21, True))
    await co.async_refresh()
    assert co.data["price_source"]["tomorrow_source"] == "sensor" and "reserve" not in co.data["price_source"]


async def test_reserve_never_with_expected_or_other_prices(hass, freezer, aioclient_mock):
    now, _, co = await _start(hass, freezer, aioclient_mock, hour=14)
    assert co.data["price_source"]["tomorrow_source"] is None and len(co.data["all_price"]) == 96    # only expected yet
    table = feed(now, 2, 0.05)
    table["rows"][150][1] = None                                                # one quarter not published
    answer(aioclient_mock, table)
    await _later(hass, freezer, co, 61)
    assert co.data["price_source"]["tomorrow_source"] is None
    # another market's prices: the two don't match
    answer(aioclient_mock, feed(now, 2, 0.05))
    other = price_sensor(1.0, False)
    other["today"] = [round(0.1 + 0.07 * ((q * 7) % 11) / 11, 4) for q in range(96)]
    hass.states.async_set("sensor.price", "0.16", other)
    await _later(hass, freezer, co, 61)
    await co.async_refresh()
    assert co.data["price_forecast"]["status"] == "mismatch" and co.data["price_source"]["tomorrow_source"] is None


async def test_reserve_off_without_the_forecast(hass, freezer, aioclient_mock):
    _, _, co = await _start(hass, freezer, aioclient_mock, hour=14, known_days=2, source="none")
    assert len(co.data["all_price"]) == 96 and co.data["price_source"]["tomorrow_source"] is None


async def test_reserve_keeps_planning_with_the_sensor_gone(hass, freezer, aioclient_mock, monkeypatch):
    price_entry = _price_integration(hass)
    now, entry, co = await _start(hass, freezer, aioclient_mock)
    reloads = _record_reloads(hass, monkeypatch)
    hass.states.async_set("sensor.price", "unavailable")
    # the next morning: nothing stored for today, a new forecast table
    freezer.move_to(dt_util.as_utc(now + timedelta(days=1)))
    answer(aioclient_mock, feed(now + timedelta(days=1), 1, 0.05))
    await co.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    await _minutes(hass, freezer, co, 30)
    assert co.last_update_success and co.data["price_source"]["reserve"] == ["today"]
    assert co.data["all_price"][:96] == [round(market(q), 5) for q in range(96)]
    assert reloads and set(reloads) == {price_entry.entry_id}                    # still reloaded
    reg = ir.async_get(hass)
    issue = reg.async_get_issue("ess_manager", f"prices_reserve_{entry.entry_id}")
    assert issue and issue.translation_placeholders["source"] == "jeroen.nl"
    assert reg.async_get_issue("ess_manager", f"prices_cached_{entry.entry_id}") is None
    assert reg.async_get_issue("ess_manager", f"input_unavailable_{entry.entry_id}") is None
    hass.states.async_set("sensor.price", "0.16", price_sensor(1.0, False))
    await _minutes(hass, freezer, co, 1)
    assert co.data["price_source"]["source"] == "sensor"
    assert reg.async_get_issue("ess_manager", f"prices_reserve_{entry.entry_id}") is None


async def test_reference_from_the_forecast_and_fallback(hass, freezer, aioclient_mock):
    now, _, co = await _start(hass, freezer, aioclient_mock, expected=0.05)
    ref = co.data["price_reference"]
    assert ref["source"] == "forecast" and ref["price"] < 0.12
    # fetched once an hour, not every cycle
    assert aioclient_mock.call_count == 1
    await _later(hass, freezer, co, 30)
    assert aioclient_mock.call_count == 1
    # a failed fetch: the last forecast is kept, and tried again an hour later
    answer(aioclient_mock, None)
    await _later(hass, freezer, co, 31)
    assert aioclient_mock.call_count == 1 and co.price_forecast.error
    assert co.data["price_forecast"]["status"] == "ready"
    await _later(hass, freezer, co, 30)
    assert aioclient_mock.call_count == 1
    # an answer that isn't a forecast is a failure too; one that's too old isn't used
    aioclient_mock.clear_requests()
    aioclient_mock.post(URL, text="<html>")
    await _later(hass, freezer, co, 31)
    assert co.price_forecast.error and co.data["price_forecast"]["status"] == "ready"
    answer(aioclient_mock, feed(now, 1, 0.05, made=now - timedelta(hours=40)))
    await _later(hass, freezer, co, 61)
    assert co.price_forecast.error is None
    assert co.data["price_forecast"]["status"] == "too_old" and co.data["price_reference"]["source"] == "week"


async def test_kept_for_a_later_check_and_restored(hass, freezer, aioclient_mock):
    now, entry, co = await _start(hass, freezer, aioclient_mock)
    assert len(co.price_forecast.runs) == 1
    run = next(iter(co.price_forecast.runs.values()))
    assert len(run["hours"]) == 96 and run["hours"][0] == [0.05, 0.02, 0.1]
    # the same forecast later, with real prices in it: the first sight stays
    answer(aioclient_mock, feed(now, 2, 0.05))
    await _later(hass, freezer, co, 61)
    assert len(next(iter(co.price_forecast.runs.values()))["hours"]) == 96
    await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aioclient_mock.call_count == 1                                       # not fetched again after a restart
    co = hass.data["ess_manager"][entry.entry_id]["coordinator"]
    assert len(co.price_forecast.runs) == 1 and co.price_forecast.line


async def test_draft_plan_after_the_known_prices(hass, freezer, aioclient_mock, monkeypatch):
    async def usage(self, conf, now):
        return [0.6] * 192

    monkeypatch.setattr(coordinator.EssManagerCoordinator, "_async_get_measured_usage_forecast", usage)
    now, entry, co = await _start(hass, freezer, aioclient_mock)
    draft = co.data["concept_plan"]
    midnight = now.replace(hour=0)
    assert datetime.fromisoformat(draft["start"]) == midnight + timedelta(days=1)      # where the known prices end
    assert datetime.fromisoformat(draft["stop"]) == midnight + timedelta(days=3)
    assert draft["blocks"] and all(datetime.fromisoformat(b["start"]) >= midnight + timedelta(days=1)
                                   and datetime.fromisoformat(b["start"]).minute == 0 for b in draft["blocks"])
    assert max(draft["battery_forecast"]) <= co.data["capacity_kwh"] + 0.01
    assert set(co.concept_log.days["2026-11-25"]) == {"d1"} and set(co.concept_log.days["2026-11-26"]) == {"d2"}
    # nothing that steers knows it
    keys = ("system_status", "control_action", "control_power_kw", "card_plans", "low_charge_plan", "high_discharge_plan",
            "battery_forecast_adjusted", "grid_use")
    with_draft = {k: co.data[k] for k in keys}

    def broken(*args, **kwargs):
        raise RuntimeError("draft")

    monkeypatch.setattr("custom_components.ess_manager.coordinator._planned_units",
                        lambda plan, real=coordinator._planned_units: real(plan) if plan is co._low_charge_plan else broken())
    co._concept_last = (None, None)
    await co.async_refresh()
    assert co.last_update_success and co.data["concept_plan"] is None and co._concept_failed
    assert {k: co.data[k] for k in keys} == with_draft
    # and when working it out for the cards or keeping it fails
    monkeypatch.undo()
    monkeypatch.setattr(coordinator.EssManagerCoordinator, "_async_get_measured_usage_forecast", usage)
    monkeypatch.setattr(coordinator.concept, "blocks", broken)
    co._concept_last, co._concept_failed = (None, None), False
    await co.async_refresh()
    assert co.last_update_success and co.data["concept_plan"] is None and co._concept_failed
    assert {k: co.data[k] for k in keys} == with_draft


async def test_not_chosen_nothing_is_fetched(hass, freezer, aioclient_mock):
    _, _, co = await _start(hass, freezer, aioclient_mock, source="none")
    assert aioclient_mock.call_count == 0
    assert co.data["price_forecast"] is None and co.data["price_reference"]["source"] == "week"
    assert co.data["concept_plan"] is None and co.concept_log.days == {}
