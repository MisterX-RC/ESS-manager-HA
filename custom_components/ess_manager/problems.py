"""Problem notices in Settings > Repairs (as of 2026.10.23).

A problem has to last a while before it becomes a notice (a sensor that's
briefly unavailable after a restart isn't worth one), and the notice goes
away by itself as soon as the problem is over. One notice per kind per
installation; its text says what's wrong and what to check.

Kinds:
- control_write_failed: direct control can't send the setpoint (the target
  entity is unavailable, gone, or the service call fails) - 5 minutes.
- input_unavailable: the battery SOC or price sensor has no usable value,
  so nothing is planned (and direct control idles) - 15 minutes.
  For prices: only when there's no stored list for today either
  (price_cache.py); the integration behind the sensor is reloaded
  meanwhile (price_reload.py) and the notice shows how often.
- prices_cached (as of 2026.11.64): the price sensor has no good prices,
  the cycle runs on the stored lists (price_cache.py), and two reloads of
  the price integration didn't bring them back.
- prices_reserve (as of 2026.12.19): the same, with the price forecast's
  source as the reserve for the days the store doesn't have.
- source_failed / forecast_failed (as of 2026.12.20): jeroen.nl gave no
  usable data for 12 hours - as the price source, or next to a price sensor.
  The check itself counts the 12 hours, also over a restart.
- no_prices (as of 2026.12.20): jeroen.nl is the price source and there's no
  price for now, also not from a price sensor - 15 minutes.
- solar_unreadable: a solar forecast sensor has no forecast the
  integration can read - available without a known attribute, or (as of
  2026.11.65) unavailable or gone after the startup grace - 15 minutes.
- battery_below_minimum: even with the plans, the battery is expected to
  drop below its minimum within the hours that have prices - 30 minutes.
- sensor_frozen (as of 2026.10.44): the battery SOC or the battery's power
  stopped updating while it still has a value (sensor_watch.py) - at once,
  the check itself waits 10 / 2 minutes.
- not_power (as of 2026.12.43): a sensor chosen as a power has a unit that
  isn't one (kWh, %, ...) or (as of 2027.1.0) a device class that isn't
  power; it isn't used - at once.
- inverter_mismatch (as of 2027.1.0): charging or discharging last night, the
  inverter's AC-in and AC-out can't belong to the battery's power
  (inverter_efficiency.py): an inverter is missing, a sensor is reversed or
  it's another one - once a day, after noon.
- update_failed (as of 2026.11.65): the cycle stops on an unexpected error
  (not one of the known reasons above) - nothing is planned and direct
  control idles - 15 minutes.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Optional, Union

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .const import (
    CONF_BATTERY_POWER_ENTITY,
    CONF_EV_ENABLED,
    CONF_EV_POWER_ENTITY,
    CONF_FLOOR_ENABLED,
    CONF_FLOOR_POWER_ENTITY,
    CONF_GRID_POWER_ENTITY,
    CONF_INVERTER_AC_IN_ENTITIES,
    CONF_INVERTER_AC_OUT_ENTITIES,
    DOMAIN,
)
from .units import power_factor, power_unit

_LOGGER = logging.getLogger(__name__)

PROBLEM_DELAYS = {
    "control_write_failed": timedelta(minutes=5),
    "input_unavailable": timedelta(minutes=15),
    "solar_unreadable": timedelta(minutes=15),
    # the check itself waits for two failed reloads of the price integration
    "prices_cached": timedelta(0),
    "prices_reserve": timedelta(0),
    # the check itself counts the 12 hours
    "source_failed": timedelta(0),
    "forecast_failed": timedelta(0),
    "no_prices": timedelta(minutes=15),
    "battery_below_minimum": timedelta(minutes=30),
    "update_failed": timedelta(minutes=15),
    # the check itself already waited (sensor_watch.py)
    "sensor_frozen": timedelta(0),
    "not_power": timedelta(0),
    "inverter_mismatch": timedelta(0),
}
PROBLEM_KINDS = tuple(PROBLEM_DELAYS)
LEARN_MORE = "https://github.com/MisterX-RC/ESS-manager-HA/blob/main/docs/control.md#problem-notices"


# the settings that ask for a power sensor -> the switch they belong to
POWER_KEYS = {
    CONF_BATTERY_POWER_ENTITY: None, CONF_GRID_POWER_ENTITY: None, CONF_INVERTER_AC_IN_ENTITIES: None, CONF_INVERTER_AC_OUT_ENTITIES: None,
    CONF_EV_POWER_ENTITY: CONF_EV_ENABLED, CONF_FLOOR_POWER_ENTITY: CONF_FLOOR_ENABLED,
}


def wrong_unit(hass: HomeAssistant, value: Any) -> dict[str, str]:
    """{sensor: its unit, and its device class when that's why} of the chosen
    one(s) that don't measure power. One that has no state or unit (yet) isn't judged."""
    out = {}
    for entity in value if isinstance(value, (list, tuple)) else [value]:
        state = hass.states.get(entity) if entity else None
        if state is None or power_unit(state.attributes) is not None:
            continue
        unit, kind = (state.attributes.get(k) for k in ("unit_of_measurement", "device_class"))
        out[entity] = str(unit) if power_factor(unit) is None else ", ".join(str(v) for v in (unit, kind) if v)
    return out


def not_power(hass: HomeAssistant, conf: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, switch in POWER_KEYS.items():
        if switch is None or conf.get(switch):
            out.update(wrong_unit(hass, conf.get(key)))
    return out


def problem_issue_id(kind: str, entry_id: str) -> str:
    return f"{kind}_{entry_id}"


def below_minimum(
    forecast: list[Any], floor_kwh: Union[float, list[float]], hours: int, tolerance_kwh: float
) -> Optional[tuple[int, float]]:
    """The first hour (1..hours) the planned battery level runs into a dip
    below floor - tolerance, as (hour, kWh); None when it doesn't. Entry i
    of `forecast` is the level at the end of hour i. A level that is
    recovering (rising) towards the floor isn't a new dip - right after a
    power cut the battery can be below the minimum with a charge planned.
    `floor_kwh` can differ per hour (as of 2026.12.14, the emergency reserve)."""
    for i in range(1, min(hours, len(forecast))):
        level, before = forecast[i], forecast[i - 1]
        if level is None or before is None:
            continue
        floor = floor_kwh[i] if isinstance(floor_kwh, list) else floor_kwh
        if level < floor - tolerance_kwh and level < before:
            return i, float(level)
    return None


class ProblemTracker:
    """When each problem started, and which notices are up."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self._since: dict[str, datetime] = {}
        self._raised: dict[str, dict[str, str]] = {}

    def report(self, kind: str, active: bool, now: datetime, placeholders: Optional[dict[str, Any]] = None) -> None:
        """This cycle's state of one problem."""
        issue_id = problem_issue_id(kind, self.entry.entry_id)
        if not active:
            self._since.pop(kind, None)
            if kind in self._raised:
                del self._raised[kind]
                ir.async_delete_issue(self.hass, DOMAIN, issue_id)
                _LOGGER.info("ESS Manager (%s): problem over - %s", self.entry.title, kind)
            return
        since = self._since.setdefault(kind, now)
        if now - since < PROBLEM_DELAYS[kind]:
            return
        values = {"entry_title": self.entry.title, **{k: str(v) for k, v in (placeholders or {}).items()}}
        if self._raised.get(kind) == values:
            return
        new = kind not in self._raised
        self._raised[kind] = values
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.ERROR if kind in ("control_write_failed", "update_failed") else ir.IssueSeverity.WARNING,
            translation_key=kind,
            translation_placeholders=values,
            learn_more_url=LEARN_MORE,
        )
        if new:
            _LOGGER.warning("ESS Manager (%s): problem notice - %s %s", self.entry.title, kind, values)

    def active(self) -> dict[str, Any]:
        """For the diagnostics / Status: what's going on, and since when."""
        return {
            kind: {"since": since.isoformat(timespec="seconds"), "notice": kind in self._raised}
            for kind, since in self._since.items()
        }

    def clear_all(self) -> None:
        for kind in PROBLEM_KINDS:
            ir.async_delete_issue(self.hass, DOMAIN, problem_issue_id(kind, self.entry.entry_id))
        self._since.clear()
        self._raised.clear()
