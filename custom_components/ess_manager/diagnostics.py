"""Diagnostics download (as of 2026.10.22): Settings > Devices & services >
ESS Manager > (three dots) > Download diagnostics.

One JSON file with everything needed to see why the integration does what
it does, instead of copying YAML out of Developer tools:
- the version, the Configure settings, the number entities and switches;
- every configured entity as the integration sees it (state, unit,
  availability; long attributes summarised - the price lists in full, a
  solar forecast sensor as the hourly kWh the integration reads from it);
- the coordinator's last result (forecasts, plans, control, heat pump, EV);
- the decision history: the moments of the last 24 hours the action,
  setpoint, status or control error changed;
- (as of 2026.11.67) the house's own data per hour that the heat pump's
  house model learns from (`house_data`, see _async_house_data).

ESS Manager stores no passwords or tokens, so nothing is redacted; the file
does contain the household's energy data and entity names. Home Assistant
only hands it to whoever clicks the button.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant, valid_entity_id
from homeassistant.loader import async_get_integration

import logging

from homeassistant.util import dt as dt_util

from . import forecasting, house_data
from .const import CONF_PRICE_ENTITY, CONF_SOLAR_FORECAST_ENTITIES, DOMAIN
from .statistics_source import async_fetch_5min_means, async_fetch_hourly_means, recorder_keep_days

_LOGGER = logging.getLogger(__name__)

# (2026.11.67) the room temperature per 5 minutes: at most this many days back
HOUSE_5MIN_DAYS = 10
FLOOR_KEYS = ("h", "run_s", "th_kwh", "t_sup", "t_ret", "p_th", "t_room", "t_slab", "room", "sp", "p_target", "heat_s", "dhw_s")

# A list attribute longer than this is summarised (length, first and last
# items) instead of copied whole.
LIST_KEEP = 12


def _jsonable(value: Any) -> Any:
    """Make `value` safe for the diagnostics JSON."""
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(v) for v in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return value.total_seconds()
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _summarise(value: Any) -> Any:
    """A long list as its length plus the first and last items."""
    if isinstance(value, (list, tuple)) and len(value) > LIST_KEEP:
        return {
            "list_length": len(value),
            "first": _jsonable(list(value[:3])),
            "last": _jsonable(value[-1]),
        }
    return _jsonable(value)


def _entity_ids(value: Any) -> list[str]:
    """Every entity id in a Configure value (strings, lists, nested dicts)."""
    found: list[str] = []
    if isinstance(value, str):
        if value[:1].isalpha() and valid_entity_id(value):
            found.append(value)
    elif isinstance(value, dict):
        for v in value.values():
            found.extend(_entity_ids(v))
    elif isinstance(value, (list, tuple)):
        for v in value:
            found.extend(_entity_ids(v))
    return found


def _entity_snapshot(hass: HomeAssistant, entity_id: str, conf: dict[str, Any]) -> dict[str, Any]:
    state = hass.states.get(entity_id)
    if state is None:
        return {"missing": True}
    attrs = dict(state.attributes)
    out: dict[str, Any] = {
        "state": state.state,
        "available": state.state not in ("unavailable", "unknown"),
        "unit": attrs.get("unit_of_measurement"),
        "device_class": attrs.get("device_class"),
        "last_updated": state.last_updated.isoformat(),
    }
    if entity_id == conf.get(CONF_PRICE_ENTITY):
        # the price lists are what the planning runs on - whole
        out["today"] = _jsonable(attrs.pop("today", None))
        out["tomorrow"] = _jsonable(attrs.pop("tomorrow", None))
    if entity_id in (conf.get(CONF_SOLAR_FORECAST_ENTITIES) or []):
        points = forecasting.solar_points_from_attributes(attrs)
        out["solar_format"] = (
            "solcast" if attrs.get("detailedHourly") else "helios" if points else "not recognised"
        )
        out["solar_hourly_kwh"] = _jsonable(points)
    skip = {"unit_of_measurement", "device_class"}
    out["attributes"] = {k: _summarise(v) for k, v in attrs.items() if k not in skip}
    return out


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    integration = await async_get_integration(hass, DOMAIN)
    conf = {**entry.data, **entry.options}
    result: dict[str, Any] = {
        "integration": {"version": str(integration.version), "home_assistant": HA_VERSION},
        "entry": {
            "title": entry.title,
            "version": entry.version,
            "state": str(entry.state),
            "data": _jsonable(dict(entry.data)),
            "options": _jsonable(dict(entry.options)),
        },
    }

    ids: list[str] = []
    for value in conf.values():
        for entity_id in _entity_ids(value):
            if entity_id not in ids:
                ids.append(entity_id)
    result["inputs"] = {entity_id: _entity_snapshot(hass, entity_id, conf) for entity_id in ids}

    stored = (hass.data.get(DOMAIN) or {}).get(entry.entry_id) or {}
    coordinator = stored.get("coordinator") if isinstance(stored, dict) else None
    if coordinator is None:
        result["coordinator"] = None
        return result

    result["coordinator"] = {
        "last_update_success": coordinator.last_update_success,
        "last_exception": repr(coordinator.last_exception) if coordinator.last_exception else None,
        # where the last unexpected error happened (as of 2026.11.65)
        "last_traceback": getattr(coordinator, "_last_traceback", None),
        "update_interval_seconds": coordinator.update_interval.total_seconds() if coordinator.update_interval else None,
        # how long a cycle takes (as of 2026.10.44): last, average and max of the last 60
        "cycle_timing": coordinator.cycle_timing(),
        # sensors that stopped updating (as of 2026.10.44): which report regularly, which are stuck
        "sensor_watch": coordinator.watch.as_dict(),
        # (2026.11.64) reloads of the integration behind the price sensor
        "price_reload": coordinator.price_reload.as_diag(),
        # (2026.11.64) the stored price lists and where this cycle's prices came from
        "price_cache": coordinator.price_cache.as_diag(),
    }
    result["numbers"] = {
        key: _jsonable(getattr(entity, "native_value", None)) for key, entity in sorted(coordinator._numbers.items())
    }
    result["switches"] = {
        "automatic_control": coordinator.controller.enabled,
        # (as of 2026.11.52) the EV charger control switch and manual charging
        "ev_charger_control": coordinator.ev_control_on,
        "ev_manual_source": coordinator.ev_manual_source,
        "heat_pump_steering": getattr(coordinator, "hp_steering_on", None),
    }
    result["decisions_24h"] = _jsonable(coordinator.decision_history())
    # the floor's learning hours (as of 2026.11.13): every hour the heat pump
    # ran for the floor, with its averages - what the emission model (U) is
    # fitted on, to see why it fits or doesn't
    floor = getattr(coordinator, "floor", None)
    if floor is not None:
        result["floor_records"] = {
            "keys": list(FLOOR_KEYS),
            "rows": [[_jsonable(r.get(k)) for k in FLOOR_KEYS] for r in (floor.records or []) if (r.get("run_s") or 0) > 0
                     or (r.get("th_kwh") or 0) > 0],
        }
    # (2026.11.67) the house's own data per hour: what the house model learns from
    house = await _async_house_data(hass, coordinator)
    if house is not None:
        result["house_data"] = house
    # a zappi's mode commands (as of 2026.11.21): when, what, how long the meter took to follow
    cmds = getattr(coordinator, "_ev_cmds", None)
    if cmds:
        result["ev_charger_commands"] = _jsonable(list(cmds))
    # the thermostat's switches (as of 2026.11.20): what its thresholds are learned from
    hp = getattr(coordinator, "hp", None)
    events = ((getattr(hp, "thermo", None) or {}).get("events") or []) if hp is not None else []
    if events:
        result["thermostat_events"] = {
            "keys": ["ts", "on", "room", "wanted", "before_s", "clean"],
            "rows": [_jsonable(e) for e in events[-200:]],
        }
    # (2026.11.28) what the last read of the thermostat's history found
    read = getattr(coordinator, "_thermo_read", None)
    if read:
        result["thermostat_read"] = _jsonable(read)
    result["data"] = _jsonable(coordinator.data)
    return result


async def _async_house_data(hass: HomeAssistant, coordinator: Any) -> dict[str, Any] | None:
    """The house's own data (as of 2026.11.67): per hour the series the heat
    pump's house model last learned from (about 60 days up to last midnight,
    from the recorder's long-term statistics and the integration's own
    store), the room temperature's lowest and highest value per hour up to
    now, the room temperature per 5 minutes of the last days (as long as the
    recorder keeps them) and all of floor control's hour records. Read only
    when the diagnostics are downloaded; a part that can't be read says why
    (`errors`) and the rest comes anyway. When the house wasn't learned
    since the start (the day's fit comes from the store) the series are
    read now, the same way (`source` read_now). None without a heat pump
    with an indoor temperature and its own metering."""
    errors: dict[str, str] = {}
    try:
        learned = bool(getattr(coordinator, "_hp_house_data", None))
        data = await coordinator.async_house_data()
    except Exception as err:  # noqa: BLE001 - the diagnostics come anyway
        _LOGGER.debug("ESS Manager: the house's data not read for the diagnostics: %s", err)
        return {"errors": {"read": f"{type(err).__name__}: {err}"}}
    if not data:
        return None
    out: dict[str, Any] = {"learned_day": data.get("day"), "source": "last_fit" if learned else "read_now",
                           "indoor_entity": data.get("indoor_id"), "errors": errors}
    try:
        out["hourly"] = house_data.pack(data.get("series") or {}, data["start"], data["end"])
    except Exception as err:  # noqa: BLE001 - the diagnostics come anyway
        out["errors"]["hourly"] = f"{type(err).__name__}: {err}"
    indoor_id = data.get("indoor_id")
    now = dt_util.utcnow()
    if indoor_id and data.get("indoor_from_stats"):
        start = dt_util.utc_from_timestamp(data["start"])
        try:
            lo = (await async_fetch_hourly_means(hass, [indoor_id], start, now, field="min")).get(indoor_id) or {}
            hi = (await async_fetch_hourly_means(hass, [indoor_id], start, now, field="max")).get(indoor_id) or {}
            mean = (await async_fetch_hourly_means(hass, [indoor_id], start, now)).get(indoor_id) or {}
            out["indoor_hourly"] = house_data.pack({"mean": mean, "min": lo, "max": hi}, data["start"], int(now.timestamp()),
                                                   digits=2)
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("ESS Manager: room temperature per hour not read for the diagnostics: %s", err)
            out["errors"]["indoor_hourly"] = f"{type(err).__name__}: {err}"
        try:
            days = min(max(recorder_keep_days(hass), 1), HOUSE_5MIN_DAYS)
            start5 = now - timedelta(days=days)
            five = (await async_fetch_5min_means(hass, [indoor_id], start5, now)).get(indoor_id) or {}
            out["indoor_5min"] = house_data.pack({"mean": five}, int(start5.timestamp()), int(now.timestamp()), step=300,
                                                 digits=2)
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("ESS Manager: room temperature per 5 minutes not read for the diagnostics: %s", err)
            out["errors"]["indoor_5min"] = f"{type(err).__name__}: {err}"
    floor = getattr(coordinator, "floor", None)
    if floor is not None:
        out["floor"] = _jsonable(house_data.floor_rows(floor.records, FLOOR_KEYS))
    return out
