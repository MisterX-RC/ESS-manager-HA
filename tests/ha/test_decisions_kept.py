"""The decisions of the last 24 hours stay over a restart (as of 2026.12.24.10)."""
from datetime import timedelta

from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.util import dt as dt_util

from custom_components.ess_manager.const import DECISION_SAVE_S
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from .conftest import base_states
from .test_cycle import _entry


def key(entry):
    return f"ess_manager_{entry.entry_id}_decisions"


def note(co, action):
    co._record_decision({"action": action, "status": action})


def actions(co):
    return [r["action"] for r in co.decision_history()]


async def test_reload_keeps_them(hass, hass_storage):
    base_states(hass, dt_util.now())
    entry, co = await _entry(hass)
    note(co, "charge")
    before = co.decision_history()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    new = hass.data["ess_manager"][entry.entry_id]["coordinator"]
    assert new is not co
    assert new.decision_history()[:len(before)] == before
    assert new.decision_history()[len(before)]["action"] == "stopped" and len(new.decision_history()) > len(before) + 1
    note(co, "discharge")                       # the old one decides nothing any more
    assert "discharge" not in actions(co)


async def test_stop_writes_right_away(hass, hass_storage):
    base_states(hass, dt_util.now())
    entry, co = await _entry(hass)
    note(co, "charge")
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    rows = hass_storage[key(entry)]["data"]["decisions"]
    assert [r["action"] for r in rows[-2:]] == ["charge", "stopped"] and rows[-1]["status"] == "Home Assistant stopping"


async def test_written_at_most_every_five_minutes(hass, hass_storage, freezer):
    base_states(hass, dt_util.now())
    entry, co = await _entry(hass)
    freezer.tick(DECISION_SAVE_S + 1)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    note(co, "charge")
    for _ in range(4):                          # new ones don't put the write off
        freezer.tick(60)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        note(co, "x")
        note(co, "charge")
        assert not any(r["action"] == "x" for r in hass_storage.get(key(entry), {"data": {"decisions": []}})["data"]["decisions"])
    freezer.tick(DECISION_SAVE_S)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert any(r["action"] == "x" for r in hass_storage[key(entry)]["data"]["decisions"])


async def test_after_a_power_cut(hass, hass_storage):
    """The last one went on until the last cycle, not until now."""
    base_states(hass, dt_util.now())
    entry, co = await _entry(hass)
    now = dt_util.now()
    iso = lambda h: (now - timedelta(hours=h)).isoformat(timespec="seconds")  # noqa: E731
    co._decisions.clear()
    co._restore_decisions({"decisions": [{"time": iso(6), "action": "charge"}]}, iso(5))
    assert [(r["time"], r["action"]) for r in co.decision_history()] == [(iso(6), "charge"), (iso(5), "stopped")]
    for seen in (None, "x", iso(9), iso(-1), 5):        # not known, or not possible
        co._decisions.clear()
        co._restore_decisions({"decisions": [{"time": iso(6), "action": "charge"}]}, seen)
        assert co.decision_history()[-1]["time"] == iso(6) and actions(co) == ["charge", "stopped"]


async def test_strange_and_old(hass, hass_storage):
    base_states(hass, dt_util.now())
    entry, co = await _entry(hass)
    now = dt_util.now()
    iso = lambda h: (now - timedelta(hours=h)).isoformat(timespec="seconds")  # noqa: E731
    co._decisions.clear()
    for stored in (None, 5, {}, {"decisions": None}, {"decisions": [5, {}, {"time": 5}, {"time": "x"}, {"time": "2026-01-01T00:00:00"}, {"time": iso(-3), "action": "a"}]}):
        co._restore_decisions(stored, None)
        assert co.decision_history() == []
    # of what is older than a day only the one that went on into it stays
    co._restore_decisions({"decisions": [{"time": iso(h), "action": a} for h, a in ((40, "a"), (30, "b"), (20, "c"), (1, "stopped"))]}, None)
    assert actions(co) == ["b", "c", "stopped"]
