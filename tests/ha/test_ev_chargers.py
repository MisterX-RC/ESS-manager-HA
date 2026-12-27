"""The car chargers ESS Manager drives: the Victron EV charging station (its
current) and, as of 2026.11.21, a myenergi zappi (its charge mode)."""
from datetime import timedelta

from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ess_manager.diagnostics import async_get_config_entry_diagnostics

from .conftest import BASE_DATA, CAR, base_states, charger_device, record_calls

EV_DATA = {"ev_enabled": True, "ev_cars": [CAR], "ev_min_current": 6, "ev_max_current": 13, "ev_phases": 1,
           "ev_predict": False, "ev_notify_services": []}


async def _setup(hass, data):
    entry = MockConfigEntry(domain="ess_manager", version=2, title="Thuis", data={**BASE_DATA, **EV_DATA, **data})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry, hass.data["ess_manager"][entry.entry_id]["coordinator"]


# -- Victron ------------------------------------------------------------------------
VICTRON = [
    ("sensor", "v-status", "evcharger_status", "ev_status"),
    ("sensor", "v-power", "evcharger_power", "ev_v_power"),
    ("sensor", "v-energy", "evcharger_total_energy", "ev_v_energy"),
    ("select", "v-mode", "evcharger_mode", "ev_mode"),
    ("number", "v-current", "evcharger_set_current", "ev_current"),
    ("switch", "v-charge", "evcharger_charge", "ev_charge"),
]


async def test_victron_charger(hass):
    now = dt_util.now()
    base_states(hass, now)
    device, ids = charger_device(hass, "victron_gx", VICTRON)
    hass.states.async_set(ids["ev_status"], "connected")
    hass.states.async_set(ids["ev_v_power"], "0", {"unit_of_measurement": "W"})
    hass.states.async_set(ids["ev_v_energy"], "500.0", {"unit_of_measurement": "kWh"})
    hass.states.async_set(ids["ev_mode"], "auto", {"options": ["manual", "auto", "scheduled"]})
    hass.states.async_set(ids["ev_current"], "6", {"min": 6, "max": 16})
    hass.states.async_set(ids["ev_charge"], "off")
    entry, coordinator = await _setup(hass, {"ev_charger": "victron", "ev_victron_device": device,
                                             "ev_energy_entity": ids["ev_v_energy"], "ev_power_entity": ids["ev_v_power"]})
    # (after the setup: loading ESS Manager's own platforms registers the real services)
    calls: list = []
    for d, sv in (("select", "select_option"), ("number", "set_value"), ("switch", "turn_on"), ("switch", "turn_off")):
        record_calls(hass, d, sv, calls)
    assert coordinator.ev.flow is not None                      # plugged in: a session
    assert calls == []                                          # no choice yet: nothing started
    coordinator.ev.set_plan({"choice": "asap", "soc": 40}, int(now.timestamp()))
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert ("select", "select_option", {"entity_id": ids["ev_mode"], "option": "manual"}) in calls
    assert ("number", "set_value", {"entity_id": ids["ev_current"], "value": 13.0}) in calls
    assert ("switch", "turn_on", {"entity_id": ids["ev_charge"]}) in calls
    attr = coordinator.data["ev"]["charger"]
    assert attr["type"] == "victron" and not attr["blocked"]
    # calm: the min current
    calls.clear()
    coordinator.ev.set_plan({"choice": "calm"}, int(now.timestamp()))
    await coordinator.async_refresh()
    assert ("number", "set_value", {"entity_id": ids["ev_current"], "value": 6.0}) in calls
    # unplugged: back to rest (manual, off)
    calls.clear()
    hass.states.async_set(ids["ev_status"], "disconnected")
    await coordinator.async_refresh()
    await coordinator.async_refresh()
    assert coordinator.ev.flow is None
    assert ("switch", "turn_off", {"entity_id": ids["ev_charge"]}) in calls


# -- zappi ---------------------------------------------------------------------------
ZAPPI = [
    ("select", "E1-20890313-charge_mode", "", "myenergi_zappi_charge_mode"),
    ("select", "E1-20890313-phase_setting_select", "", "myenergi_zappi_phase_setting"),
    ("sensor", "E1-20890313-status", "", "myenergi_zappi_status"),
    ("sensor", "E1-20890313-plug_status", "", "myenergi_zappi_plug_status"),
    ("sensor", "E1-20890313-charge_added", "", "myenergi_zappi_charge_added_session"),
    ("binary_sensor", "E1-20890313-locked", "", "myenergi_zappi_locked"),
    ("binary_sensor", "E1-20890313-charge_when_locked", "", "myenergi_zappi_charge_when_locked"),
]


async def test_zappi_charger(hass, freezer):
    now = dt_util.now()
    base_states(hass, now)
    device, ids = charger_device(hass, "myenergi", ZAPPI)
    mode, plug, status = ids["myenergi_zappi_charge_mode"], ids["myenergi_zappi_plug_status"], ids["myenergi_zappi_status"]
    hass.states.async_set(mode, "Stopped", {"options": ["Fast", "Eco", "Eco+", "Stopped"]})
    hass.states.async_set(plug, "EV Connected")
    hass.states.async_set(status, "Paused")
    hass.states.async_set(ids["myenergi_zappi_locked"], "on")
    hass.states.async_set(ids["myenergi_zappi_charge_when_locked"], "on")
    entry, coordinator = await _setup(hass, {"ev_charger": "zappi", "ev_zappi_device": device,
                                             "ev_energy_entity": "sensor.ev_energy", "ev_power_entity": "sensor.ev_power"})
    calls: list = []
    record_calls(hass, "select", "select_option", calls, apply_state=False)
    from custom_components.ess_manager.coordinator import zappi_entities

    found = zappi_entities(hass, device)
    assert found["mode"] == mode and found["plug"] == plug and found["status"] == status
    assert found["session_energy"] == ids["myenergi_zappi_charge_added_session"]
    assert coordinator.ev.flow is not None and calls == []      # plugged in, no choice: stays Stopped
    attr = coordinator.data["ev"]["charger"]
    assert attr["type"] == "zappi" and not attr["blocked"] and attr["zappi_mode"] == "Stopped"

    # now: Fast
    coordinator.ev.set_plan({"choice": "asap", "soc": 40}, int(now.timestamp()))
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert calls == [("select", "select_option", {"entity_id": mode, "option": "Fast"})]
    # (2026.11.30) the zappi doesn't take it on: not again right away, but after 3 minutes
    await coordinator.async_refresh()
    assert len(calls) == 1
    freezer.tick(timedelta(seconds=200))
    await coordinator.async_refresh()
    assert len(calls) == 2 and calls[-1][2]["option"] == "Fast"
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert "try 2" in diag["ev_charger_commands"][-1]["why"]
    # it shows Fast: taken on; not sent again while the plan stays the same - also after a change in the app
    hass.states.async_set(mode, "Fast", {"options": ["Fast", "Eco", "Eco+", "Stopped"]})
    await coordinator.async_refresh()
    hass.states.async_set(mode, "Eco", {"options": ["Fast", "Eco", "Eco+", "Stopped"]})
    await coordinator.async_refresh()
    freezer.tick(timedelta(seconds=400))
    await coordinator.async_refresh()
    assert len(calls) == 2
    # the meter follows after 70 s: the delay in the diagnostics
    freezer.tick(timedelta(seconds=70))
    hass.states.async_set("sensor.ev_power", "2800", {"unit_of_measurement": "W", "device_class": "power"})
    await coordinator.async_refresh()
    diag = await async_get_config_entry_diagnostics(hass, entry)
    cmd = diag["ev_charger_commands"][-1]
    assert cmd["to"] == "Fast" and cmd["from"] == "Stopped" and cmd["power_after_w"] == 2800

    # slowly: Eco; the sun: Stopped (2026.11.31 - Eco+ chases the house battery)
    coordinator.ev.set_plan({"choice": "calm"}, int(now.timestamp()))
    await coordinator.async_refresh()
    assert calls[-1][2]["option"] == "Eco" or hass.states.get(mode).state == "Eco"
    coordinator.ev.set_plan({"choice": "solar"}, int(now.timestamp()))
    await coordinator.async_refresh()
    assert calls[-1][2]["option"] == "Stopped"

    # the car stops by itself well short of the goal: Completed -> done, "stopped early"
    hass.states.async_set(status, "Charging")
    await coordinator.async_refresh()
    hass.states.async_set("sensor.ev_energy", "501.0", {"unit_of_measurement": "kWh", "state_class": "total_increasing",
                                                         "device_class": "energy"})
    hass.states.async_set(status, "Completed")
    await coordinator.async_refresh()
    assert coordinator.ev.flow["done"] and coordinator.data["ev"]["charger"]["session"]["stopped_early"] is not None

    # locked without "charge when locked": blocked, on the card
    hass.states.async_set(ids["myenergi_zappi_charge_when_locked"], "off")
    await coordinator.async_refresh()
    assert coordinator.data["ev"]["charger"]["blocked"]

    # unplugged: back to Stopped, once
    calls.clear()
    hass.states.async_set(plug, "EV Disconnected")
    hass.states.async_set(status, "Paused")
    await coordinator.async_refresh()
    await coordinator.async_refresh()
    assert coordinator.ev.flow is None
    assert calls == [("select", "select_option", {"entity_id": mode, "option": "Stopped"})]
    await coordinator.async_refresh()
    assert len(calls) == 1
    hass.states.async_set(mode, "Stopped", {"options": ["Fast", "Eco", "Eco+", "Stopped"]})
    freezer.tick(timedelta(seconds=400))
    await coordinator.async_refresh()
    assert len(calls) == 1 and not coordinator.ev.rest_charger


async def test_zappi_gives_up_after_a_few_tries(hass, freezer):
    """(2026.11.30) a zappi that never takes a mode on: sent 4 times, then a warning and left alone."""
    now = dt_util.now()
    base_states(hass, now)
    device, ids = charger_device(hass, "myenergi", ZAPPI)
    mode = ids["myenergi_zappi_charge_mode"]
    hass.states.async_set(mode, "Stopped", {"options": ["Fast", "Eco", "Eco+", "Stopped"]})
    hass.states.async_set(ids["myenergi_zappi_plug_status"], "EV Connected")
    hass.states.async_set(ids["myenergi_zappi_status"], "Paused")
    entry, coordinator = await _setup(hass, {"ev_charger": "zappi", "ev_zappi_device": device,
                                             "ev_energy_entity": "sensor.ev_energy", "ev_power_entity": "sensor.ev_power"})
    calls: list = []
    record_calls(hass, "select", "select_option", calls, apply_state=False)
    coordinator.ev.set_plan({"choice": "asap", "soc": 40}, int(now.timestamp()))
    for _ in range(8):
        await coordinator.async_refresh()
        freezer.tick(timedelta(seconds=200))
    assert len(calls) == 4
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert "didn't take on Fast" in (coordinator._ev_error or "")


async def test_victron_grid_window_keeps_the_battery_out(hass, freezer):
    """A "full by" grid window: the car's power goes on top of the grid setpoint
    (as of 2026.10.27), so the house battery doesn't feed the car."""
    from datetime import datetime

    tz = dt_util.get_default_time_zone()
    freezer.move_to(dt_util.as_utc(datetime(2026, 11, 9, 14, 1, tzinfo=tz)))
    now = dt_util.now()
    base_states(hass, now)
    q = (now.hour * 60 + now.minute) // 15
    today = [0.40] * 96
    for i in range(q, q + 8):
        today[i] = 0.10                     # the next two hours cheap
    hass.states.async_set("sensor.price", "0.10", {"today": today, "tomorrow": [0.40] * 96, "tomorrow_valid": True,
                                                  "unit_of_measurement": "EUR/kWh"})
    device, ids = charger_device(hass, "victron_gx", VICTRON)
    hass.states.async_set(ids["ev_status"], "connected")
    hass.states.async_set(ids["ev_v_power"], "0", {"unit_of_measurement": "W"})
    hass.states.async_set(ids["ev_v_energy"], "500.0", {"unit_of_measurement": "kWh"})
    hass.states.async_set(ids["ev_mode"], "auto", {"options": ["manual", "auto", "scheduled"]})
    hass.states.async_set(ids["ev_current"], "6", {"min": 6, "max": 16})
    hass.states.async_set(ids["ev_charge"], "off")
    entry, coordinator = await _setup(hass, {"ev_charger": "victron", "ev_victron_device": device,
                                             "ev_energy_entity": ids["ev_v_energy"], "ev_power_entity": ids["ev_v_power"]})
    calls: list = []
    for d, sv in (("select", "select_option"), ("number", "set_value"), ("switch", "turn_on"), ("switch", "turn_off")):
        record_calls(hass, d, sv, calls)
    # full by 20:00, 4 kWh (60 -> 80 % of 20 kWh): the cheap quarters now
    coordinator.ev.set_plan({"choice": "deadline", "day": "today", "hour": "20:00", "soc": 60}, int(now.timestamp()))
    await coordinator.async_refresh()
    flow = coordinator.ev.flow
    assert flow["windows"] and flow["windows"][0][0] <= now.timestamp() < flow["windows"][0][1]
    assert ("switch", "turn_on", {"entity_id": ids["ev_charge"]}) in calls
    hass.states.async_set(ids["ev_v_power"], "3000", {"unit_of_measurement": "W"})
    await coordinator.async_refresh()
    assert coordinator._ev_offset_w == 3000.0
    # (2026.12.22) the car takes 0.6 kW: measured, on the card and in the diagnostics
    hass.states.async_set(ids["ev_v_power"], "600", {"unit_of_measurement": "W"})
    hass.states.async_set(ids["ev_status"], "charging")
    for _ in range(36):
        freezer.tick(timedelta(minutes=1))
        await coordinator.async_refresh()
    diag = (await async_get_config_entry_diagnostics(hass, entry))["ev_charging"]
    assert diag["session"]["share"] < 0.75 and diag["per_quarter"][-1]["kw"] == 0.6 and diag["charger"]["auto"] is True
    assert diag["charger"]["charge_on"] is True and diag["per_quarter"][-1]["mode"] == "manual"


async def test_victron_full_by_after_the_known_prices_waits(hass, freezer):
    """A "full by" after the known prices (as of 2026.11.57): the known
    quarters only up to the reference price of the last week - all dearer
    here, so it waits for the next day's prices, planned from their end on."""
    from datetime import datetime

    tz = dt_util.get_default_time_zone()
    freezer.move_to(dt_util.as_utc(datetime(2026, 11, 18, 17, 1, tzinfo=tz)))
    now = dt_util.now()
    base_states(hass, now)
    hass.states.async_set("sensor.price", "0.40", {"today": [0.40] * 96, "tomorrow": [0.40] * 96, "tomorrow_valid": True,
                                                  "unit_of_measurement": "EUR/kWh"})
    device, ids = charger_device(hass, "victron_gx", VICTRON)
    hass.states.async_set(ids["ev_status"], "connected")
    hass.states.async_set(ids["ev_v_power"], "0", {"unit_of_measurement": "W"})
    hass.states.async_set(ids["ev_v_energy"], "500.0", {"unit_of_measurement": "kWh"})
    hass.states.async_set(ids["ev_mode"], "auto", {"options": ["manual", "auto", "scheduled"]})
    hass.states.async_set(ids["ev_current"], "6", {"min": 6, "max": 16})
    hass.states.async_set(ids["ev_charge"], "off")
    entry, coordinator = await _setup(hass, {"ev_charger": "victron", "ev_victron_device": device,
                                             "ev_energy_entity": ids["ev_v_energy"], "ev_power_entity": ids["ev_v_power"]})
    # a week of days that were cheap: the reference price 0.10
    for k in range(1, 8):
        coordinator.savings.prices[(now.date() - timedelta(days=k)).isoformat()] = [0.10] * 96
    calls: list = []
    for d, sv in (("select", "select_option"), ("number", "set_value"), ("switch", "turn_on"), ("switch", "turn_off")):
        record_calls(hass, d, sv, calls)
    coordinator.ev.set_plan({"choice": "deadline", "day": "after", "hour": "07:00", "soc": 60}, int(now.timestamp()))
    await coordinator.async_refresh()
    plan = coordinator.ev.flow["plan"]
    prices_end = int(datetime(2026, 11, 20, 0, 0, tzinfo=tz).timestamp())
    assert abs(plan["price_ref"] - 0.10) < 1e-6 and plan["wait_from"] == prices_end and plan["wait_kwh"] > 0
    assert coordinator.ev.flow["windows"] == [[prices_end, prices_end + len(plan["quarters"]) * 900]]
    # between windows as always: the charger on its Auto mode (the sun only), not on a current of its own
    assert not any(c[0] == "select" and c[2].get("option") == "manual" for c in calls)


# -- EV charger control switch and manual charging (as of 2026.11.52) -----------------
def _switch_entity(hass, entry, key):
    from homeassistant.helpers import entity_registry as er
    from homeassistant.helpers.entity_platform import async_get_platforms

    eid = er.async_get(hass).async_get_entity_id("switch", "ess_manager", f"{entry.entry_id}_{key}")
    for platform in async_get_platforms(hass, "ess_manager"):
        if platform.domain == "switch" and eid in platform.entities:
            return platform.entities[eid]
    raise AssertionError(f"no switch {key}")


async def test_ev_control_switch_and_manual_victron(hass, freezer):
    """Off: the plan isn't sent to the charger; the card's buttons drive it
    once; from the grid the setpoint covers the car, from the battery not.
    Automatic control off switches it off and keeps it off."""
    import pytest
    from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

    now = dt_util.now()
    base_states(hass, now)
    device, ids = charger_device(hass, "victron_gx", VICTRON)
    hass.states.async_set(ids["ev_status"], "connected")
    hass.states.async_set(ids["ev_v_power"], "0", {"unit_of_measurement": "W"})
    hass.states.async_set(ids["ev_v_energy"], "500.0", {"unit_of_measurement": "kWh"})
    hass.states.async_set(ids["ev_mode"], "auto", {"options": ["manual", "auto", "scheduled"]})
    hass.states.async_set(ids["ev_current"], "6", {"min": 6, "max": 16})
    hass.states.async_set(ids["ev_charge"], "off")
    entry, coordinator = await _setup(hass, {"ev_charger": "victron", "ev_victron_device": device,
                                             "ev_energy_entity": ids["ev_v_energy"], "ev_power_entity": ids["ev_v_power"]})
    ev_switch = _switch_entity(hass, entry, "ev_charger_control")
    auto_switch = _switch_entity(hass, entry, "automatic_control")
    assert ev_switch.is_on and coordinator.ev_auto()
    manual = coordinator.data["ev"]["manual"]
    assert manual["auto"] and manual["switch"] == ev_switch.entity_id and manual["connected"]
    # while the plan drives it, the buttons are refused
    with pytest.raises(ServiceValidationError):
        await coordinator.async_ev_manual("fast", None)

    calls: list = []
    for d, sv in (("select", "select_option"), ("number", "set_value"), ("switch", "turn_on"), ("switch", "turn_off")):
        record_calls(hass, d, sv, calls)
    await ev_switch.async_turn_off()
    assert not coordinator.ev_auto()
    # a plan is chosen, but nothing goes to the charger
    coordinator.ev.set_plan({"choice": "asap", "soc": 40}, int(now.timestamp()))
    await coordinator.async_refresh()
    assert calls == []
    manual = coordinator.data["ev"]["manual"]
    assert not manual["auto"] and manual["active"] == "off" and manual["source"] == "grid" and manual["battery_steered"]
    # "fast" by hand: manual mode, the max current, charging on - once
    await coordinator.async_ev_manual("fast", None)
    assert ("select", "select_option", {"entity_id": ids["ev_mode"], "option": "manual"}) in calls
    assert ("number", "set_value", {"entity_id": ids["ev_current"], "value": 13.0}) in calls
    assert ("switch", "turn_on", {"entity_id": ids["ev_charge"]}) in calls
    n = len(calls)
    await coordinator.async_refresh()
    assert len(calls) == n                                      # not again (nor the plan's values)
    assert coordinator.data["ev"]["manual"]["active"] == "fast"
    # from the grid: the setpoint covers what the car takes
    hass.states.async_set(ids["ev_v_power"], "3000", {"unit_of_measurement": "W"})
    await coordinator.async_refresh()
    assert coordinator._ev_offset_w == 3000.0
    # from the battery: no offset (stored)
    await coordinator.async_ev_manual(None, "battery")
    await coordinator.async_refresh()
    assert coordinator.ev_manual_source == "battery" and coordinator._ev_offset_w == 0.0
    # "slow" and "off"
    await coordinator.async_ev_manual("slow", None)
    assert ("number", "set_value", {"entity_id": ids["ev_current"], "value": 6.0}) in calls
    await coordinator.async_refresh()
    assert coordinator.data["ev"]["manual"]["active"] == "slow"
    await coordinator.async_ev_manual("off", None)
    assert calls[-1] == ("switch", "turn_off", {"entity_id": ids["ev_charge"]})
    # Automatic control off: EV charger control goes off too and can't come back on
    await ev_switch.async_turn_on()
    assert ev_switch.is_on
    await auto_switch.async_turn_off()
    assert not ev_switch.is_on and not coordinator.ev_control_on
    assert hass.states.get(ev_switch.entity_id).state == "off"
    with pytest.raises(HomeAssistantError):
        await ev_switch.async_turn_on()
    await coordinator.async_refresh()
    assert not coordinator.data["ev"]["manual"]["can_auto"] and not coordinator.data["ev"]["manual"]["battery_steered"]
    # both back on: the plan's values go to the charger again
    await auto_switch.async_turn_on()
    assert not ev_switch.is_on                                  # stays off until switched on itself
    calls.clear()
    await ev_switch.async_turn_on()
    await coordinator.async_refresh()
    assert ("number", "set_value", {"entity_id": ids["ev_current"], "value": 13.0}) in calls
    assert ("switch", "turn_on", {"entity_id": ids["ev_charge"]}) in calls
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["switches"]["ev_charger_control"] is True and diag["switches"]["ev_manual_source"] == "battery"


async def test_ev_manual_zappi_no_notifications(hass, freezer):
    """zappi by hand: slow = Eco, fast = Fast, off = Stopped; plugging in
    while it's off sends no notification (with it on, it does)."""
    import pytest
    from homeassistant.exceptions import ServiceValidationError

    now = dt_util.now()
    base_states(hass, now)
    device, ids = charger_device(hass, "myenergi", ZAPPI)
    mode, plug, status = ids["myenergi_zappi_charge_mode"], ids["myenergi_zappi_plug_status"], ids["myenergi_zappi_status"]
    hass.states.async_set(mode, "Stopped", {"options": ["Fast", "Eco", "Eco+", "Stopped"]})
    hass.states.async_set(plug, "EV Disconnected")
    hass.states.async_set(status, "Paused")
    hass.states.async_set(ids["myenergi_zappi_locked"], "off")
    hass.states.async_set(ids["myenergi_zappi_charge_when_locked"], "on")
    sent: list = []
    record_calls(hass, "notify", "phone", sent, apply_state=False)
    entry, coordinator = await _setup(hass, {"ev_charger": "zappi", "ev_zappi_device": device,
                                             "ev_energy_entity": "sensor.ev_energy", "ev_power_entity": "sensor.ev_power",
                                             "ev_notify_services": ["phone"]})
    calls: list = []
    record_calls(hass, "select", "select_option", calls)
    ev_switch = _switch_entity(hass, entry, "ev_charger_control")
    await ev_switch.async_turn_off()
    # no car: the buttons are refused
    with pytest.raises(ServiceValidationError):
        await coordinator.async_ev_manual("fast", None)
    assert coordinator.data["ev"]["manual"]["connected"] is False
    # plugged in while driven by hand: no question on the phone
    hass.states.async_set(plug, "EV Connected")
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert coordinator.ev.flow is not None and sent == []
    for action, zmode in (("slow", "Eco"), ("fast", "Fast"), ("off", "Stopped")):
        await coordinator.async_ev_manual(action, None)
        assert calls[-1] == ("select", "select_option", {"entity_id": mode, "option": zmode})
        await coordinator.async_refresh()
        assert coordinator.data["ev"]["manual"]["active"] == action
    assert coordinator._ev_cmds[-1]["why"] == "manual_off"
    # unplug and plug in with it on: the question goes out (the same set-up notifies)
    await ev_switch.async_turn_on()
    hass.states.async_set(plug, "EV Disconnected")
    await coordinator.async_refresh()
    hass.states.async_set(plug, "EV Connected")
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert sent
