"""All hours there are, once (2026.12.35) - energy_history.py, with the real recorder."""
from datetime import datetime, timedelta, timezone

from homeassistant.components.recorder.statistics import async_import_statistics
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

from custom_components.ess_manager import energy_history as eh

from .test_energy_hours import _energy, _meta

NOW = datetime(2026, 12, 30, 1, 20, tzinfo=timezone.utc)


def _money(hass, sid, start, amounts):
    total, rows = 0.0, []
    for i, v in enumerate(amounts):
        total += v
        rows.append({"start": start + timedelta(hours=i), "sum": total, "state": total})
    async_import_statistics(hass, {**_meta(sid, "EUR", False), "unit_class": None}, rows)


async def test_everything_in_parts(recorder_mock, hass, monkeypatch):
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    prefs = {"energy_sources": [{"type": "grid", "stat_energy_from": "sensor.in", "stat_energy_to": "sensor.out", "stat_cost": "sensor.paid"},
                                {"type": "solar", "stat_energy_from": "sensor.roof"}]}

    async def get(_hass):
        return prefs

    monkeypatch.setattr(eh, "async_get_energy_prefs", get)
    assert [p async for p in eh.async_energy_history(hass, {}, NOW.timestamp())] == []          # no statistics at all
    hass.data["energy"] = {"cost_sensors": {"sensor.out": "sensor.got", "sensor.in": "sensor.not_this_one"}}
    monkeypatch.setattr(eh, "PART_HOURS", 1000)
    begin = datetime(2023, 3, 10, 7, tzinfo=timezone.utc)       # years before the rest, and then a long time nothing
    recent = datetime(2026, 12, 30, 1, tzinfo=timezone.utc) - timedelta(hours=900)
    _energy(hass, "sensor.in", begin, [1.0] * 1500)
    _energy(hass, "sensor.roof", recent, [0.5] * 900)
    _money(hass, "sensor.paid", begin, [0.25] * 1500)
    _money(hass, "sensor.got", begin, [0.1] * 1500)
    async_import_statistics(hass, _meta("sensor.soc", "%", True), [{"start": recent + timedelta(hours=i), "mean": 50.0} for i in range(900)])
    await async_wait_recording_done(hass)
    parts = [p async for p in eh.async_energy_history(hass, {"battery_soc_entity": "sensor.soc"}, NOW.timestamp())]
    hours = {}          # the meter stood at 100 kWh when it began: like Home Assistant, that is in its first hour
    for p in parts:
        e = p["energy"]
        assert max(len(e[f] or []) for f in (*eh.FIELDS, "soc")) <= 1000
        for f in ("import", "solar", "soc"):
            hours.update({(f, e["start"] + i * 3600): v for i, v in enumerate(e[f] or []) if v is not None})
    assert sum(v for (f, _), v in hours.items() if f == "import") == 1600 and min(t for _, t in hours) - begin.timestamp() == 0
    assert sum(1 for f, _ in hours if f == "solar") >= 899 and sum(1 for f, _ in hours if f == "soc") == 900
    assert len(parts) <= 5                      # the empty years in between don't go along
    days = parts[0]["costs"]
    assert all(p["costs"] == [] for p in parts[1:]) and days[1] == ["2023-03-11", 6.0, 2.4] and len(days) in (63, 64)
    assert ["2023-03-26", 5.75, 2.3] in days    # a day of 23 hours
    assert dt_util.as_local(NOW).date().isoformat() not in {d[0] for d in days}


def test_which_costs():
    old = {"energy_sources": [{"type": "grid", "flow_from": [{"stat_energy_from": "a", "stat_cost": "a_cost"}, {"stat_energy_from": "b", "stat_cost": None}],
                               "flow_to": [{"stat_energy_to": "c"}]}, {"type": "gas", "stat_energy_from": "g", "stat_cost": "g_cost"}, None]}
    assert eh.cost_ids(old, {"b": "b_made", "c": "c_made", "g": "x"}) == ({"a_cost", "b_made"}, {"c_made"})
    assert eh.cost_ids(old, None) == ({"a_cost"}, set()) and eh.cost_ids(None, 5) == (set(), set())
