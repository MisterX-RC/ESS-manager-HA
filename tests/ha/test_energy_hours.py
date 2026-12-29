"""The energy per hour for the shared diagnostics (as of 2026.12.33) - energy_hours.py, with the real recorder."""
from datetime import datetime, timedelta, timezone

from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import async_import_statistics
from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

from custom_components.ess_manager import energy_hours as eh

NOW = datetime(2026, 12, 30, 1, 20, tzinfo=timezone.utc)
SOURCES = {"energy_sources": [
    {"type": "grid", "stat_energy_from": "sensor.in", "stat_energy_to": "sensor.out"},
    {"type": "solar", "stat_energy_from": "sensor.roof"}, {"type": "solar", "stat_energy_from": "sensor.shed"},
    {"type": "battery", "stat_energy_from": "sensor.dis", "stat_energy_to": "sensor.cha"}]}


def _meta(sid, unit, mean):
    return {"statistic_id": sid, "source": "recorder", "name": None, "unit_of_measurement": unit, "has_sum": not mean,
            "unit_class": None if mean else "energy", "mean_type": StatisticMeanType.ARITHMETIC if mean else StatisticMeanType.NONE}


def _energy(hass, sid, start, amounts, unit="kWh", skip=()):
    total, rows = 100.0, []
    for i, v in enumerate(amounts):
        total += v
        if i not in skip:
            rows.append({"start": start + timedelta(hours=i), "sum": total, "state": total})
    async_import_statistics(hass, _meta(sid, unit, False), rows)


async def test_hours_from_the_recorder(recorder_mock, hass, monkeypatch):
    async def prefs(_hass):
        return SOURCES

    monkeypatch.setattr(eh, "async_get_energy_prefs", prefs)
    end = datetime(2026, 12, 30, 1, tzinfo=timezone.utc)
    begin = end - timedelta(hours=1500)             # over two months: more than one piece
    _energy(hass, "sensor.in", begin, [0.5] * 1500)
    _energy(hass, "sensor.out", begin, [100.0] * 1500, unit="Wh")
    _energy(hass, "sensor.roof", begin, [1.0] * 1500, skip=(1498, 1499))
    _energy(hass, "sensor.shed", begin + timedelta(hours=1000), [0.25] * 499)
    async_import_statistics(hass, _meta("sensor.soc", "%", True), [{"start": begin + timedelta(hours=i), "mean": 40.04 + i / 1500} for i in range(1500)])
    await async_wait_recording_done(hass)
    conf = {"battery_soc_entity": "sensor.soc"}
    hours, reaches = await eh.async_energy_hours(hass, conf, None, NOW.timestamp())
    assert reaches == end.timestamp() and hours["step"] == 3600
    n = len(hours["import"])
    # from the first hour there is something (the very first change of a meter isn't always known)
    assert n in (1499, 1500) and hours["start"] == reaches - n * 3600
    assert {len(hours[f]) for f in (*eh.FIELDS, "soc")} == {n}
    assert set(hours["import"][1:]) == {0.5} and set(hours["export"][1:]) == {0.1}
    assert hours["solar"][600] == 1.0 and hours["solar"][-3] == 1.25
    assert hours["solar"][-2] == 0.25 and hours["solar"][-1] is None        # one of two, none of them
    assert hours["battery_charge"] == [None] * n                            # chosen, but it has nothing
    assert hours["soc"][-1] == 41.0
    # after that: from three days before what's known
    hours, _ = await eh.async_energy_hours(hass, conf, reaches - 86400, NOW.timestamp())
    assert hours["start"] == reaches - 86400 - 72 * 3600 and len(hours["import"]) == 96
    # a server that knows of a time ahead, no level sensor, no meters
    hours, _ = await eh.async_energy_hours(hass, {}, reaches, NOW.timestamp())
    assert hours["soc"] is None and len(hours["import"]) == 72

    async def nothing(_hass):
        return None

    monkeypatch.setattr(eh, "async_get_energy_prefs", nothing)
    assert await eh.async_energy_hours(hass, conf, None, NOW.timestamp()) == (None, reaches)


def test_only_finished_hours_and_no_negative_ones():
    assert eh.until(datetime(2026, 12, 30, 1, 10, tzinfo=timezone.utc).timestamp()) == datetime(2026, 12, 30, 0, tzinfo=timezone.utc).timestamp()
    out = eh.columns({"import": ["a"], "export": []}, {"a": {3600: -5.0, 7200: 1.0}}, {}, 0, 10800)
    assert out == {"start": 3600, "step": 3600, "import": [0.0, 1.0], "export": None, "solar": None, "battery_charge": None,
                   "battery_discharge": None, "soc": None}
