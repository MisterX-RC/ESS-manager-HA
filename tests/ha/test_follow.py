"""Does the inverter follow the setpoint, and did the plan itself change
(as of 2026.12.24.1) - follow.py and its place in the cycle."""
import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ess_manager.follow import Follow, judge

from .conftest import BASE_DATA, base_states, record_calls

OBS = {"action": "charge", "asked_w": 7000, "readback_w": 7000, "grid_w": None, "battery_w": None, "soc": 50.0, "min_soc": 20.0,
       "max_charge_w": 10000, "max_discharge_w": 10000, "house_w": 500, "skip": False, "car": False}
SELL = {**OBS, "action": "discharge", "asked_w": -7000, "readback_w": -7000}


@pytest.mark.parametrize("change,want", [
    ({}, None),
    ({"readback_w": 0}, "setpoint"),
    ({"readback_w": 6500}, None),
    ({"readback_w": 0, "grid_w": 6900}, None),                          # only the readback is behind
    ({"grid_w": 600, "battery_w": 0}, "power"),
    ({"grid_w": 600}, "power"),
    ({"grid_w": 6000}, None),                                           # within 15 %
    ({"grid_w": 5900}, "power"),
    ({"grid_w": 5900, "battery_w": 5900}, "power"),
    ({"grid_w": 5000, "battery_w": 6000}, None),                        # the battery does get it (sun)
    ({"grid_w": 5900, "battery_w": 5200, "max_charge_w": 6000}, None),  # its own maximum
    ({"grid_w": 9000}, None),                                           # more than asked
    ({"grid_w": 900, "asked_w": 1200, "readback_w": 1200}, None),       # small: 300 W
    ({"grid_w": 850, "asked_w": 1200, "readback_w": 1200}, "power"),
    ({"grid_w": 7000, "battery_w": -2000}, None),                       # the car or the house takes it: it does follow
    ({"grid_w": 600, "battery_w": 0, "soc": 96.0}, None),               # nearly full
    ({"asked_w": 15000, "readback_w": 15000, "max_charge_w": 5500, "grid_w": 6000, "battery_w": 5200}, None),   # its own maximum
    ({"battery_w": 0}, "power"),
    ({"battery_w": 0, "soc": 99.0}, None),
    ({"battery_w": 900}, None),                                         # without the grid power: rather silent
    ({"battery_w": 0, "car": True}, None),
    ({"battery_w": 0, "house_w": 6000}, None),
    ({"battery_w": 0, "asked_w": 1700, "readback_w": 1700}, None),
    ({"battery_w": 0, "skip": True}, None),
    ({"asked_w": None}, None),
    ({"action": "something_else", "readback_w": 0}, None),
    ({"action": "idle", "asked_w": 0, "readback_w": 5000}, "setpoint"),
])
def test_what_counts_for_a_charge(change, want):
    assert judge({**OBS, **change}) == want


@pytest.mark.parametrize("change,want", [
    ({"grid_w": 700, "battery_w": 200}, None),                          # the readback stayed behind, the battery rests
    ({"grid_w": 700, "battery_w": -250}, None),
    ({"battery_w": 0}, None),
    ({"grid_w": 100, "battery_w": 1500}, None),                         # only what the sun has left
    ({"grid_w": 6900, "battery_w": 6000}, "setpoint"),                  # the charge just goes on
    ({"grid_w": 0, "battery_w": -700}, "setpoint"),                     # the battery runs the house
    ({"battery_w": 1500}, "setpoint"),                                  # from the sun or the grid: not known
    ({"grid_w": 700}, "setpoint"),
    ({"readback_w": 0, "grid_w": 0, "battery_w": -700}, None),          # as before
    ({"action": "idle", "grid_w": 700, "battery_w": 0}, "setpoint"),
])
def test_what_counts_for_the_house_from_the_grid(change, want):
    assert judge({**OBS, "action": "grid_use", "asked_w": 0, **change}) == want


@pytest.mark.parametrize("change,want", [
    ({"grid_w": -6800, "battery_w": -7300}, None),
    ({"grid_w": 300, "battery_w": -200}, "power"),
    ({"grid_w": -6000, "battery_w": -6000}, None),
    ({"grid_w": -5000, "battery_w": -5500}, "power"),
    ({"grid_w": 300, "battery_w": -200, "soc": 22.0}, None),            # at its minimum
    ({"grid_w": 300, "battery_w": -200, "soc": 9.0, "min_soc": 0.0}, None),
    ({"battery_w": 0}, "power"),
    ({"battery_w": -3000}, None),
])
def test_what_counts_for_a_sale(change, want):
    assert judge({**SELL, **change}) == want


def _run(f, t, minutes, obs, usable=True):
    for _ in range(minutes):
        t += 60
        f.step(t, obs, usable)
    return t


def test_stopped_and_over_again():
    f = Follow()
    good, bad = {**OBS, "grid_w": 7000, "battery_w": 6500}, {**OBS, "grid_w": 600, "battery_w": 0}
    t = _run(f, 0, 30, good)
    assert f.attribute()["state"] == "ok" and not f.events
    t = _run(f, t, 9, bad)
    assert f.attribute()["state"] == "ok"                               # not long enough
    t = _run(f, t, 3, bad)
    (e,) = f.attribute()["events"]
    assert f.attribute()["state"] == "problem" and e["to"] is None and e["stopped"] and e["what"] == "power"
    assert (e["asked_kw"], e["grid_kw"], e["battery_kw"]) == (7.0, 0.6, 0.0)
    t = _run(f, t, 1, good)
    t = _run(f, t, 1, bad)                                              # a hiccup doesn't end it
    assert f.events[0]["to"] is None
    t = _run(f, t, 5, good)
    assert f.events[0]["to"] is not None and f.attribute()["state"] == "problem"    # until it's been seen
    f.seen()
    assert f.attribute()["state"] == "ok" and len(f.attribute()["events"]) == 1
    # the store: the same after a restart
    g = Follow()
    g.restore(f.as_store())
    assert g.events == f.events
    # gone after a day, seen or not
    f.events[0]["seen"] = False
    f.step(t + 86400 + 60, good, True)
    assert not f.events


def test_a_readback_that_stays_behind_after_a_charge():
    f, house = Follow(), {**OBS, "action": "grid_use", "asked_w": 0, "grid_w": 700, "battery_w": 200}
    t = _run(f, 0, 60, {**OBS, "grid_w": 6900, "battery_w": 6000})
    t = _run(f, t, 30, house)
    assert f.attribute()["state"] == "ok" and not f.events
    # the charge that really goes on is still told
    _run(f, t, 30, {**house, "grid_w": 6900, "battery_w": 6000})
    assert f.attribute()["state"] == "problem" and f.events[0]["what"] == "setpoint"


def test_less_than_asked():
    f = Follow()
    t = _run(f, 0, 12, {**OBS, "grid_w": 4900, "battery_w": 4500})
    (e,) = f.events
    assert e["partial"] and (e["asked_kw"], e["grid_kw"]) == (7.0, 4.9)
    _run(f, t, 60, {**OBS, "grid_w": 0, "battery_w": 0})                # and then hardly anything
    assert not f.events[0]["partial"]
    # now and then below it: not 10 minutes in a row
    g, t = Follow(), 0
    for _ in range(10):
        t = _run(g, t, 8, {**OBS, "grid_w": 5500, "battery_w": 5000})
        t = _run(g, t, 1, {**OBS, "grid_w": 6900, "battery_w": 6000})
    assert not g.events
    h = Follow()
    _run(h, 0, 12, {**SELL, "grid_w": -4900, "battery_w": -5000})
    assert h.events[0]["partial"]


def test_never_charged_and_a_run_as_planned():
    f = Follow()
    t = _run(f, 0, 15, {**OBS, "readback_w": 0, "battery_w": -800})
    assert not f.events[0]["stopped"] and f.events[0]["what"] == "setpoint" and f.events[0]["readback_kw"] == 0.0
    # still not taken over after the charge: the same event
    t = _run(f, t, 15, {**OBS, "action": "idle", "asked_w": 0, "readback_w": 4000})
    assert len(f.events) == 1 and f.events[0]["to"] is None
    t = _run(f, t, 5, {**OBS, "action": "idle", "asked_w": 0, "readback_w": 0})
    assert f.events[0]["to"] is not None and not f.runs
    t = _run(f, t, 20, {**SELL, "battery_w": -7000})
    t = _run(f, t, 1, {**OBS, "action": "idle", "asked_w": 0, "readback_w": 0})
    assert [r["action"] for r in f.runs] == ["discharge"]
    # Automatic control off: nothing to say
    _run(f, t, 1, OBS, usable=False)
    assert f.attribute() is None


def test_away_for_a_while():
    f = Follow()
    t = _run(f, 0, 8, {**OBS, "readback_w": 0})
    f.step(t + 1800, {**OBS, "readback_w": 0}, True)
    assert not f.events                                                 # what happened meanwhile isn't known


def _charge(start, soc, stop=None, kind="charge"):
    return {"kind": kind, "start": start, "stop": stop or start + 3600, "soc": soc}


def _plan(f, t, minutes, items, soc=30.0, prices=1, settings=None):
    for _ in range(minutes):
        t += 60
        f.note_plan(t, items, soc, prices, settings)
    return t


def test_the_plan_changed():
    f = Follow()
    H = 3600
    first = [_charge(5 * H, 60), _charge(7 * H, 80), {"kind": "grid", "start": 9 * H, "stop": 10 * H, "soc": None}]
    t = _plan(f, 0, 10, first)
    assert not f.changes
    t = _plan(f, t, 3, [_charge(5 * H, 40)], prices=2)                  # flapping
    t = _plan(f, t, 3, first, prices=2)
    assert not f.changes
    f._plan["buy"]["prices"] = 1
    t = _plan(f, t, 8, [_charge(5 * H, 40)], prices=2)
    (c,) = f.changes
    assert (c["what"], c["why"], c["soc0"], c["soc1"], c["side"]) == ("amount", "prices", 80, 40, "buy")
    # small steps add up, but aren't new prices
    for soc in (44, 47, 52):
        t = _plan(f, t, 40, [_charge(5 * H, soc)], prices=2)
    assert [c["why"] for c in f.changes] == ["prices", "forecast"]
    # done: gone from the plan without a word, and the next one is a new plan
    t = _plan(f, 6 * H, 10, [_charge(8 * H, 90)], soc=52, prices=2)
    assert len(f.changes) == 2
    # off, because of a setting
    t = _plan(f, t, 10, [], soc=52, prices=2, settings=[1])
    assert (f.changes[-1]["what"], f.changes[-1]["why"]) == ("dropped", "settings")


def test_moved_and_back():
    f, H = Follow(), 3600
    t = _plan(f, 0, 5, [_charge(6 * H, 80)])
    t = _plan(f, t, 7, [_charge(9 * H, 80)])
    assert f.changes[-1]["what"] == "moved" and f.changes[-1]["start1"] == 9 * H
    _plan(f, t, 7, [_charge(6 * H, 80)])
    assert not f.changes                                                # back again within half an hour


async def test_in_the_cycle(hass, freezer):
    """The Victron doesn't take the setpoint over: the triangle, and gone after Got it."""
    now = dt_util.now().replace(hour=12, minute=1, second=0, microsecond=0)
    freezer.move_to(now)
    base_states(hass, now)
    calls: list = []
    entry = MockConfigEntry(domain="ess_manager", version=2, title="Thuis", data={
        **BASE_DATA, "grid_setpoint_entity": "sensor.setpoint", "grid_power_entity": "sensor.grid", "grid_power_sign": "export_positive"})
    hass.states.async_set("sensor.setpoint", "4000", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.grid", "-0.2", {"unit_of_measurement": "kW"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    record_calls(hass, "number", "set_value", calls)
    co = hass.data["ess_manager"][entry.entry_id]["coordinator"]
    status = next(s.entity_id for s in hass.states.async_all("sensor") if "card_entities" in s.attributes)
    for _ in range(14):
        freezer.tick(60)
        await co.async_refresh()
        await hass.async_block_till_done()
    shown = hass.states.get(status).attributes["follow"]
    assert shown["state"] == "problem" and shown["events"][0]["what"] == "setpoint"
    assert shown["events"][0]["readback_kw"] == 4.0 and shown["events"][0]["grid_kw"] == 0.2
    hass.states.async_set("sensor.setpoint", "0", {"unit_of_measurement": "W"})
    for _ in range(5):
        freezer.tick(60)
        await co.async_refresh()
    assert co.data["follow"]["state"] == "problem" and co.data["follow"]["events"][0]["to"]
    await hass.services.async_call("ess_manager", "plan_check_seen", {"entity_id": status}, blocking=True)
    assert co.data["follow"]["state"] == "ok"
    from custom_components.ess_manager.diagnostics import async_get_config_entry_diagnostics
    assert "samples" in (await async_get_config_entry_diagnostics(hass, entry))["coordinator"]["follow"]
    # Automatic control off: no icon
    co.controller.enabled = False
    await co.async_refresh()
    assert co.data["follow"] is None


def test_the_charge_going_on_now():
    """(2026.12.24.7) during a charge the popup said nothing was charged: only a finished one was listed."""
    f = Follow()
    good, bad = {**OBS, "grid_w": 7000, "battery_w": 6500}, {**OBS, "grid_w": 600, "battery_w": 0}
    f.step(60, {**OBS, "action": "idle", "asked_w": 0, "readback_w": 0}, True)
    assert f.attribute()["now"] is None
    t = _run(f, 60, 1, good)
    assert f.attribute()["now"] == {"action": "charge", "from": 120, "soc0": 50.0, "soc1": 50.0}
    t = _run(f, t, 30, {**good, "soc": 62.0})
    assert f.attribute()["now"]["soc1"] == 62.0 and not f.attribute()["runs"]
    f.step(t + 60, {**OBS, "action": "idle", "asked_w": 0, "readback_w": 0}, True)     # done: listed once
    assert f.attribute()["now"] is None and len(f.attribute()["runs"]) == 1
    t = _run(f, t + 60, 12, good)                                       # shortly after: the same one, going on again
    assert f.attribute()["now"]["from"] == 120 and not f.attribute()["runs"]
    t = _run(f, t, 12, bad)                                             # it went wrong: an event, not "going on"
    assert f.attribute()["now"] is None and f.attribute()["state"] == "problem"
    f.step(t + 60, good, False)
    assert f.attribute() is None
