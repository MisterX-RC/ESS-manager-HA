"""DataUpdateCoordinator that ties the forecasting pipeline and the five
planning engines together every minute (and at every quarter boundary), reading live entity state and
the user-tunable `number` entities, and persisting the plans' self-locking
state (and the full-charge-plan's "last time the battery was full" tracker)
across Home Assistant restarts.
"""
from __future__ import annotations

import asyncio
import math
import functools
import os
import time
import traceback
import zlib
from collections import deque

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

import aiohttp
from astral import Observer
from astral.sun import elevation

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util

from . import control, display, forecasting, plans, transport, units
from .ev_runtime import EvRuntime
from . import ev_charger as evc, ev_manual as evm, ev_notify as evn
from . import heatpump
from .heatpump_runtime import HeatPumpRuntime
from . import heatpump_house
from . import heat_override as ho
from . import thermostat
from . import accuracy
from .accuracy_runtime import AccuracyRuntime
from .problems import ProblemTracker, below_minimum, not_power, wrong_unit
from . import follow
from . import pace
from .balance_log import BalanceLog
from .inverter_efficiency import BATTERY_DAYS, InverterEfficiency, battery_round_trip, known_levels, night as efficiency_night, total as power_total
from .loop_time import LoopTime
from . import sensor_watch as sw
from . import price_incl as pi
from . import price_reference
from . import reserve
from . import capacity_test as ct
from . import capacity_test_texts as ctt
from .price_reload import PriceReloader
from . import price_cache as pc
from . import concept
from . import price_forecast as pf
from . import price_schedule, price_source
from . import savings as sv
from . import floor_control as fc
from .const import (
    CONF_BATTERY_SOC_ENTITY,
    CONF_BATTERY_VOLTAGE_ENTITY,
    CONF_DAYS_SINCE_FULL_CHARGE_ENTITY,
    CONF_ENABLE_FULL_CHARGE_PLAN,
    CONF_ENABLE_NEGATIVE_PRICE_PLAN,
    CONF_ENABLE_SPIKE_PLAN,
    CONF_EV_CARS,
    CONF_EV_CHARGER,
    CONF_EV_NOTIFY,
    CONF_EV_VICTRON_DEVICE,
    CONF_EV_ZAPPI_DEVICE,
    EV_CHARGER_VICTRON,
    EV_CHARGER_ZAPPI,
    CONF_HP_COOL_ENTITIES,
    CONF_HP_ENABLED,
    CONF_HP_HEAT_ENTITIES,
    CONF_HP_INDOOR_ENTITY,
    CONF_HP_COP_ENTITY,
    CONF_HP_THERMAL_ENTITY,
    CONF_HP_ELECTRIC_TOTAL_ENTITY,
    CONF_NIGHT_LIMIT_ENABLED,
    CONF_NIGHT_CHARGE_SPEED_KW,
    CONF_NIGHT_DISCHARGE_SPEED_KW,
    DEFAULT_NIGHT_CHARGE_SPEED_KW,
    DEFAULT_NIGHT_DISCHARGE_SPEED_KW,
    CONF_HP_BUFFER_ENABLED,
    CONF_FLOOR_COOL_CLIMATE_ENTITY,
    CONF_FLOOR_COOL_SWITCH_ENTITY,
    CONF_FLOOR_DEMAND_ENTITY,
    CONF_FLOOR_ENABLED,
    CONF_FLOOR_HELPER_ENTITY,
    CONF_FLOOR_POWER_ENTITY,
    CONF_FLOOR_PUMP_ENTITY,
    CONF_FLOOR_RETURN_ENTITY,
    CONF_FLOOR_SETPOINT_ENTITY,
    CONF_FLOOR_SLAB_ENTITY,
    CONF_FLOOR_QUBE_DEVICE,
    QUBE_STATUS_KEY,
    QUBE_VALVE_KEY,
    CONF_FLOOR_SUPPLY_ENTITY,
    FLOOR_REQUIRED,
    CONF_HP_HOURLY_ENABLED,
    HP_STEERING_PLAN,
    FLOOR_PLAN,
    NUM_FLOOR_MAX_RETURN,
    NUM_FLOOR_MIN_TEMP,
    NUM_HP_DAY_TEMP,
    NUM_HP_NIGHT_TEMP,
    NUM_HP_BUFFER_DELTA,
    NUM_HP_DAY_FROM,
    NUM_HP_NIGHT_FROM,
    CONF_HP_METER,
    CONF_HP_OUTDOOR_ENTITY,
    CONF_HP_SETPOINT_ENTITY,
    CONF_HP_TOTAL_ENTITY,
    CONF_HP_WEATHER_ENTITY,
    CONF_HP_WIND_DIR_ENTITY,
    CONF_HP_WIND_ENTITY,
    DEFAULT_HP_METER,
    HP_METER_NONE,
    HP_METER_SEPARATE,
    HP_METER_TOTAL,
    CONF_EV_ENABLED,
    CONF_EV_ENERGY_ENTITY,
    CONF_EV_MAX_CURRENT,
    CONF_EV_MIN_CURRENT,
    CONF_EV_PHASES,
    CONF_EV_POWER_ENTITY,
    CONF_EV_PREDICT,
    DEFAULT_EV_MAX_CURRENT,
    DEFAULT_EV_MIN_CURRENT,
    DEFAULT_EV_PHASES,
    DEFAULT_EV_PREDICT,
    EV_DAYS,
    CONF_FULL_CHARGE_TRACKING_SOURCE,
    CONF_GRID_SETPOINT_ENTITY,
    CONF_GRID_SETPOINT_SIGN,
    DEFAULT_GRID_SETPOINT_SIGN,
    CONF_HIGH_CELL_VOLTAGE_ENTITY,
    CONF_LOW_CELL_VOLTAGE_ENTITY,
    CONF_CAPACITY_TEST_NOTIFY,
    CAPACITY_TEST_PLAN,
    NUM_TEST_CUTOFF_V,
    NUM_TEST_POWER_KW,
    NUM_TEST_STOP_V,
    CONF_MAX_BATTERY_CHARGE_SPEED_KW,
    CONF_MAX_BATTERY_DISCHARGE_SPEED_KW,
    CONF_CHARGE_EFFICIENCY_PERCENT,
    CONF_DISCHARGE_EFFICIENCY_PERCENT,
    CONF_PRICE_ENTITY,
    CONF_SOLAR_FORECAST_ENTITIES,
    CONF_USAGE_CONSUMPTION_ENTITIES,
    CONF_USAGE_LOOKBACK_WEEKS,
    CONF_USAGE_SOURCE,
    CONF_VOLTAGE_DIFF_ENTITY,
    DEFAULT_FULL_CHARGE_TARGET_VOLTAGE,
    DEFAULT_FULL_CHARGE_TRACKING_SOURCE,
    DEFAULT_MAX_BATTERY_CHARGE_SPEED_KW,
    DEFAULT_MAX_BATTERY_DISCHARGE_SPEED_KW,
    DEFAULT_CHARGE_EFFICIENCY_PERCENT,
    DEFAULT_DISCHARGE_EFFICIENCY_PERCENT,
    DEFAULT_USAGE_LOOKBACK_WEEKS,
    DOMAIN,
    FORECAST_HOURS,
    FULL_CHARGE_TRACKING_EXTERNAL_SENSOR,
    NUM_BATTERY_CAPACITY_KWH,
    NUM_CHARGE_SPEED_KW,
    NUM_DISCHARGE_SPEED_KW,
    NUM_FULL_CHARGE_INTERVAL_DAYS,
    NUM_FULL_CHARGE_MAX_HOLD_MINUTES,
    NUM_FULL_CHARGE_TARGET_VOLTAGE,
    NUM_MAX_SOC_PERCENT,
    NUM_MIN_SOC_PERCENT,
    NUM_MIN_SOC_SURPLUS_PERCENT,
    NUM_MINIMUM_CHARGE_MINUTES,
    NUM_MINIMUM_CHARGE_TARGET_KWH,
    NUM_NEGATIVE_PRICE_CHARGE_SPEED_KW,
    NUM_NEGATIVE_PRICE_THRESHOLD,
    NUM_SAFETY_BUFFER_PERCENT,
    NUM_TRANSPORT_TARIFF,
    NUM_PLANNING_HORIZON_HOURS,
    NUM_SPIKE_DISCHARGE_SPEED_KW,
    NUM_SPIKE_MARGIN,
    DEFAULT_RESERVE_HOURS,
    NUM_RESERVE_HOURS,
    NUM_SPIKE_MIN_SOC_PERCENT,
    PLAN_ENABLED_DEFAULTS,
    STORAGE_VERSION,
    STORAGE_KEY_SUFFIX,
    UPDATE_INTERVAL_SECONDS,
    DECISION_HISTORY_HOURS,
    DECISION_HISTORY_MAX,
    DECISION_SAVE_S,
    DECISION_STOPPED,
    USAGE_SOURCE_CONSUMPTION_SENSOR,
    USAGE_SOURCE_ENERGY_DASHBOARD,
    CONF_ENABLE_GRID_USE_PLAN,
    CONF_BATTERY_POWER_ENTITY,
    CONF_GRID_POWER_ENTITY,
    CONF_GRID_POWER_SIGN,
    GRID_POWER_EXPORT_POSITIVE,
    CONF_INVERTER_AC_IN_ENTITIES,
    CONF_INVERTER_AC_OUT_ENTITIES,
    CONF_INVERTER_DC_SOLAR,
    CONF_PRICE_FORECAST,
    CONF_PRICE_INCL_MODE,
    CONF_PRICE_INCL_ENTITY,
    CONF_PRICE_PURCHASE_FEE,
    CONF_PRICE_ENERGY_TAX,
    CONF_PRICE_VAT_PERCENT,
    DEFAULT_PRICE_VAT_PERCENT,
    CONF_BATTERY_POWER_SIGN,
    BATTERY_POWER_DISCHARGE_POSITIVE,
)
from .controller import ControlSettings, EssController
from .energy_source import async_get_energy_prefs
from . import house_rc
from .statistics_source import async_fetch_hourly_means, async_fetch_state_changes, async_fetch_hourly_sums, async_last_recorded_state
from .statistics_source import async_fetch_5min_changes, async_fetch_5min_soc, async_fetch_5min_stats, async_fetch_numeric_states, recorder_keep_days
from .statistics_source import async_fetch_daily
from .share import APPROVED as SHARE_APPROVED, Share
from .usage_forecast import (
    SHORT_HOURS,
    _as_list,
    _week_sample,
    apply_short_term,
    household_hour,
    short_term_offset,
    HISTORY_NONE,
    HISTORY_STATUS_NONE,
    compute_usage_forecast_detailed,
    compute_usage_forecast_from_consumption_detailed,
    energy_prefs_to_sources,
    ev_hourly_history,
    measured_hours,
    summarize_usage_history,
    usage_cache_is_stale,
)

_LOGGER = logging.getLogger(__name__)

# (as of 2026.11.43) the daily house fit waits for yesterday's last hour in the
# statistics: retried every LAST_HOUR_RETRY_S, at most LAST_HOUR_WAIT_S after midnight
LAST_HOUR_RETRY_S = 300
LAST_HOUR_WAIT_S = 7200

# Repairs issue kind for a usage forecast that is mostly without history
# (as of v0.3.5) - see _update_usage_history_issue.
USAGE_HISTORY_ISSUE = "usage_forecast_no_history"

# Idle grid-setpoint tolerance window (W). The original hardcoded -30W as
# "idle" because that specific Victron install's setpoint never quite sat at
# 0. Generalized to 0W here - if your inverter has a similar quirk, that's a
# small constant worth reintroducing as another number entity later.
IDLE_SETPOINT_W = 0.0
IDLE_TOLERANCE_W = 50.0

# The first minutes after a (re)start (as of 2026.10.14): no plans while a
# solar forecast sensor or the usage statistics aren't there yet - planning
# with "no sun" or "no household usage" could start a wrong charge or sale
# right away. After this it plans with what there is, as before.
STARTUP_GRACE = timedelta(minutes=10)


# the house from the grid at low prices (as of 2026.10.41): the battery's
# power within this of 0 W counts as 0; the grid setpoint never goes above
GRID_USE_DEADBAND_W = 30.0
GRID_USE_MAX_KW = 25.0
# a zappi (as of 2026.11.21): mode commands kept for the diagnostics; the
# meter has followed a command once it moved this much (W); given up after (s)
ZAPPI_CMD_KEEP = 30
ZAPPI_FOLLOW_W = 300.0
ZAPPI_FOLLOW_MAX_S = 900
# (as of 2026.11.30) a mode the zappi hasn't taken on is sent again after
# this long (s; the myenergi cloud takes up to a minute, and the integration
# shows the old mode for a moment after a command), at most this many times
ZAPPI_RETRY_S = 180
ZAPPI_TRIES = 4
# solar export (as of 2026.10.41): the battery keeps charging at this, the
# solar above it goes to the grid
SOLAR_EXPORT_BATTERY_W = 1000.0
# share of the battery's deviation corrected per step (the minute cycle and
# the fast loop): with a sensor that lags a little, the whole of it would
# overshoot - 60% settles in a few steps without (as of 2026.10.41)
LOOP_GAIN = 0.6
# the fast loop skips a step this soon after the minute cycle (same reading)
FAST_LOOP_MIN_GAP_S = 8.0


def ev_energy_entity(conf: dict[str, Any]) -> Optional[str]:
    """The car charger's energy statistic when the EV feature is on (as of
    2026.10.11) - taken out of the household usage history - else None."""
    if not conf.get(CONF_EV_ENABLED):
        return None
    return conf.get(CONF_EV_ENERGY_ENTITY) or None


def hp_meter(conf: dict[str, Any]) -> Optional[str]:
    """The heat pump's metering when the heat pump model is on (as of
    2026.10.16), else None."""
    if not conf.get(CONF_HP_ENABLED):
        return None
    return conf.get(CONF_HP_METER) or DEFAULT_HP_METER


def hp_energy_entities(conf: dict[str, Any]) -> tuple[list[str], list[str]]:
    """(heating entities, cooling entities) - the total sensor counts as
    heating; none for 'no own metering'."""
    meter = hp_meter(conf)
    if meter == HP_METER_SEPARATE:
        return [e for e in conf.get(CONF_HP_HEAT_ENTITIES) or [] if e], [e for e in conf.get(CONF_HP_COOL_ENTITIES) or [] if e]
    if meter == HP_METER_TOTAL and conf.get(CONF_HP_TOTAL_ENTITY):
        return [conf[CONF_HP_TOTAL_ENTITY]], []
    return [], []


def _float_state(state: Any) -> Optional[float]:
    try:
        return float(state.state)
    except (TypeError, ValueError, AttributeError):
        return None


WIND_FACTORS = {"m/s": 1.0, "km/h": 1 / 3.6, "mph": 0.44704, "kn": 0.514444, "ft/s": 0.3048}


def _state_in_unit(hass: HomeAssistant, entity_id: Optional[str], kilo_units: tuple[str, ...], factor: float) -> Optional[float]:
    """An entity's numeric state; multiplied by `factor` when its unit is
    one of `kilo_units` (kW -> W, Wh -> kWh, ...). None when unknown."""
    if not entity_id:
        return None
    state = hass.states.get(entity_id)
    if state is None or state.state in (None, "unknown", "unavailable"):
        return None
    try:
        value = float(state.state)
    except (TypeError, ValueError):
        return None
    if state.attributes.get("unit_of_measurement") in kilo_units:
        value *= factor
    return value


def _power_w(hass: HomeAssistant, entity_id: Optional[str]) -> Optional[float]:
    """A power sensor in W. None when unknown, and (as of 2026.12.43) for a
    sensor of something else: 14 kWh in the battery isn't 14 W."""
    value = _state_in_unit(hass, entity_id, (), 1.0)
    if value is None:
        return None
    factor = units.power_unit(hass.states.get(entity_id).attributes)
    return None if factor is None else value * factor


def _report_times(hass: HomeAssistant, entity_id: Optional[str]) -> tuple[Optional[float], Optional[float]]:
    """(last reported, last updated) of an entity as epoch seconds (as of
    2026.10.44, for the frozen-sensor check); None without the entity."""
    state = hass.states.get(entity_id) if entity_id else None
    if state is None:
        return None, None
    updated = state.last_updated.timestamp()
    reported = getattr(state, "last_reported", None)
    return (reported.timestamp() if reported is not None else updated), updated


def _noon_before(noon: datetime, days: int = 1) -> datetime:
    """The local noon `days` earlier - 23 or 25 hours when the clock changes."""
    return datetime.combine(noon.date() - timedelta(days=days), noon.time(), noon.tzinfo)


def _is_dark(latitude: float, longitude: float, ts: float) -> bool:
    """The sun is far enough down for no solar power."""
    return elevation(Observer(latitude, longitude), datetime.fromtimestamp(ts, timezone.utc)) < -3.0


def _efficiency(percent: Any) -> float:
    """A 50-100 % efficiency setting as a 0.5-1.0 fraction (anything
    unreadable counts as 100 %, i.e. no losses)."""
    try:
        value = float(percent)
    except (TypeError, ValueError):
        return 1.0
    return min(max(value, 50.0), 100.0) / 100.0


def _float_or(value: Any, default: float) -> float:
    try:
        return float(value) if value is not None else default
    except (TypeError, ValueError):
        return default


def _get_float_state(
    hass: HomeAssistant, entity_id: Optional[str], default: Optional[float] = 0.0
) -> Optional[float]:
    """Read one entity's state as a float, or `default` if it's missing/
    unavailable/non-numeric. `default` accepts None (not just a float) so a
    caller can tell "no reading available" apart from any real number -
    used by the low/high cell voltage fields below, where a missing reading
    on either side has to cancel the whole computed differential rather
    than silently substituting some fallback voltage into the subtraction.
    """
    if not entity_id:
        return default
    state = hass.states.get(entity_id)
    if state is None or state.state in (None, "unknown", "unavailable"):
        return default
    try:
        return float(state.state)
    except (TypeError, ValueError):
        return default



def zappi_entities(hass: HomeAssistant, device_id: Optional[str]) -> dict[str, str]:
    """A zappi's entities (myenergi integration) by role - ev_charger.ZAPPI_SUFFIXES:
    the platform and the end of the unique id (as of 2026.11.21)."""
    if not device_id:
        return {}
    out: dict[str, str] = {}
    for entry in er.async_entries_for_device(er.async_get(hass), device_id):
        if entry.disabled_by:
            continue
        for role, (domain, suffix) in evc.ZAPPI_SUFFIXES.items():
            if entry.domain == domain and (entry.unique_id or "").endswith(suffix):
                out.setdefault(role, entry.entity_id)
    return out

def _planned_units(plan: dict[str, Any]) -> tuple[dict[int, str], dict[int, float]]:
    """The quarters of a low charge plan: {unit: charge / grid}, {unit: kWh}."""
    kinds: dict[int, str] = {}
    kwh: dict[int, float] = {}
    for u, v in zip(plan.get("grid_units") or [], plan.get("grid_unit_kwh") or []):
        kinds[u], kwh[u] = concept.GRID, v
    for block in (plan.get("blocks") or []) if plan.get("active") else []:
        span = range(int(block["start_unit"]), int(block["end_unit"]))
        for u in span:
            kinds[u], kwh[u] = concept.CHARGE, float(block.get("kwh") or 0.0) / len(span)
    return kinds, kwh


class EssManagerCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Owns the whole compute pipeline for one ESS Manager config entry."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{entry.entry_id}",
            update_interval=timedelta(seconds=UPDATE_INTERVAL_SECONDS),
        )
        self.hass = hass
        self.entry = entry
        self.store = Store(hass, STORAGE_VERSION, f"{DOMAIN}_{entry.entry_id}{STORAGE_KEY_SUFFIX}")
        # Prices including taxes (as of 2026.10.44) - price_incl.py; the
        # learned quarters in their own store, saved only when one is added.
        self.price_store = Store(hass, STORAGE_VERSION, f"{DOMAIN}_{entry.entry_id}_prices")
        # sharing the diagnostics with the maker (as of 2026.12.32), off by default - share.py
        self.share = Share(hass, entry)
        self.price_model = pi.PriceModel()
        self._price_incl_entity: Optional[str] = None
        self._price_sampled_ts = 0.0
        self._buy_line: tuple[float, float] = (1.0, 0.0)
        self._price_reference_attr: Optional[dict[str, Any]] = None
        self._price_reference_days: dict[str, Optional[float]] = {}
        self._price_reference_expected = False
        # end of the fill hold (epoch, 2026.11.66): a charge planned while the
        # battery was about to run low is finished without the reference
        self._price_ref_fill_until: Optional[float] = None
        # What the battery saves (as of 2026.11.0) - savings.py; the days in
        # their own store, worked out in the background.
        self.savings_store = Store(hass, STORAGE_VERSION, f"{DOMAIN}_{entry.entry_id}_savings")
        self.savings = sv.SavingsData()
        self._savings_sources: Optional[dict[str, list[str]]] = None
        self._savings_sources_at = 0.0
        self._savings_task: Any = None

        self._numbers: dict[str, Any] = {}

        self._negative_price_plan: Optional[dict] = None
        self._spike_plan: Optional[dict] = None
        self._low_charge_plan: Optional[dict] = None
        self._high_discharge_plan: Optional[dict] = None
        self._full_charge_plan: Optional[dict] = None
        self._last_full_reached: Optional[datetime] = None
        # (as of 2026.12.2) the balancing hold after a charge to full
        self._last_plan_action: Optional[str] = None
        self._balance_hold = False
        self._restored = False
        # A setting changed (a number entity, or Configure saved; as of
        # v0.5.12): the next cycle checks running windows again instead of
        # keeping them locked - see request_replan.
        # A (re)start plans everything afresh, running windows included
        # (as of 2026.10.14): a stored window may stem from other settings
        # or another day.
        self._replan_requested = 1
        self._started_logged = False
        self._solar_format_warned: set[str] = set()
        # Decision history for the diagnostics download (as of 2026.10.22):
        # only the moments the action, setpoint, status or control error
        # changed, kept for 24 hours (in memory - starts empty after a restart).
        self._decisions: deque[dict[str, Any]] = deque(maxlen=DECISION_HISTORY_MAX * follow.KEEP_DAYS)
        # (2026.12.44) the prices of the days the maker's server misses: {day: {start, step, sell, buy, incl}}
        self._price_days: dict[str, dict[str, Any]] = {}
        # (as of 2026.12.24.10) kept over a restart; not in the state above, that's written every minute
        self.decision_store = Store(hass, STORAGE_VERSION, f"{DOMAIN}_{entry.entry_id}_decisions")
        self._decisions_pending = False     # a write is on its way
        self._decisions_closed = False      # stopped: nothing after it
        self._last_solar_mode: Optional[str] = None
        # the emergency reserve (as of 2026.12.14): until when it may be
        # refilled in the cheapest quarters, and the most it asks for in the
        # next 24 hours (the car's own plan works before it)
        self._reserve_refill: Optional[dict[str, float]] = None
        self._reserve_peak_kwh = 0.0

        # Statistics-based usage-forecast cache - recomputed once per hour,
        # on the first cycle after the hour changes, not every cycle
        # (see usage_forecast.usage_cache_is_stale).
        self._usage_forecast_cache: Optional[list[float]] = None
        self._usage_forecast_computed_at: Optional[datetime] = None
        # What the Energy-dashboard usage source last detected (see
        # _async_get_energy_dashboard_usage_forecast) - exposed on the Status
        # sensor so it can be checked against the Energy dashboard itself.
        self._energy_dashboard_sources: Optional[dict[str, list[str]]] = None
        # How much history the cached usage forecast is based on (as of
        # v0.3.5) - see usage_forecast.summarize_usage_history. Shown on its
        # own diagnostic sensor (not on Status, whose state automations
        # trigger on), logged when it changes, and a Repairs notice while
        # most of the forecast has no history at all.
        self._usage_history: Optional[dict[str, Any]] = None
        self._usage_history_logged_status: Optional[str] = None
        # Today's measured hours (as of v0.5.1) - see usage_forecast.measured_hours;
        # computed with the usage forecast, from the same statistics.
        self._measured_today: Optional[dict[str, Any]] = None
        self._measured_today_at: Optional[datetime] = None
        # The short-term correction (as of 2026.11.33): the forecast each hour
        # had when it began, and what was measured in it (in memory - after a
        # restart the correction waits for three hours of its own)
        self._usage_seen: dict[int, float] = {}
        self._usage_measured: dict[int, float] = {}
        self._usage_measured_at: Optional[datetime] = None
        self._usage_short: Optional[dict[str, Any]] = None
        # Transport tariff factors (as of v0.4.0) - transport_factors.json,
        # read once (in an executor) the first time a tariff above 0 is set.
        self._transport_factors: Optional[dict[int, list[float]]] = None
        # Direct control (as of v0.2.14) - see controller.py.
        self.controller = EssController(hass, entry.title)
        # See STARTUP_GRACE: when this run started, and whether the usage
        # forecast is a stand-in (statistics couldn't be read, nothing cached).
        self._started_at = dt_util.now()
        self._usage_missing = False
        # the last unexpected error's frames (as of 2026.11.65, diagnostics)
        self._last_traceback: Optional[list[str]] = None
        # The electric car (as of 2026.10.11) - see ev_runtime.py.
        self.ev = EvRuntime()
        # the Victron charger (as of 2026.10.27): what was written to it
        # (entity -> (value, monotonic time)), its last error, and the grid
        # setpoint offset that keeps the house battery out of a grid window
        self._ev_writes: dict[str, tuple[Any, float]] = {}
        # (2026.11.30) the zappi's mode commands while no car is plugged in (no flow to keep them in)
        self._zappi_rest_applied: dict[str, Any] = {}
        self._ev_error: Optional[str] = None
        # a zappi (as of 2026.11.21): each mode command and how long the power
        # (the charger's own meter) took to follow - for the diagnostics, to
        # learn the cloud's delay; the command still waiting for that
        self._ev_cmds: list[dict[str, Any]] = []
        self._ev_cmd_wait: Optional[dict[str, Any]] = None
        self._ev_offset_w = 0.0
        # a charger without Victron (as of 2026.10.40): until when the house
        # battery's running charge goes on (epoch) - the car's energy in it
        # comes from the grid (the setpoint goes up by what the car takes)
        self._ev_charge_until: Optional[float] = None
        # the house from the grid (as of 2026.10.41): the grid setpoint (kW)
        # sent last minute while doing so, None otherwise
        self._grid_use_kw: Optional[float] = None
        # solar export (as of 2026.10.41): the same, for the export setpoint
        self._export_kw: Optional[float] = None
        # the fast loop (as of 2026.10.41): what the last cycle decided, and when
        self._fast: Optional[dict[str, Any]] = None
        # the night limit on the battery (as of 2026.11.22): {action, kw, extra} of the loop
        self._night_loop: Optional[dict[str, Any]] = None
        self._loop_ts = 0.0
        # the duration of the last cycles in ms (as of 2026.10.44)
        self._cycle_ms: list[float] = []
        # (as of 2026.12.24.2) of those, the time on the main loop itself
        self._loop_cycle = LoopTime()
        self._loop_fast = LoopTime()
        self._loop_entities = LoopTime()
        self._ev_target: Optional[dict[str, Any]] = None
        # The heat pump model (as of 2026.10.16) - see heatpump_runtime.py.
        self.hp = HeatPumpRuntime()
        # whether the cached usage forecast left the heat pump out
        self._usage_hp_subtracted = False
        self._hp_weather: dict[str, Any] = {}
        self._hp_weather_at: Optional[datetime] = None
        self._hp_backfill_tried_at: Optional[datetime] = None
        self._hp_hourly: list[dict[str, Any]] = []
        self._hp_wind_factor = 1.0
        # (as of 2026.11.54) wind from the weather entity: the hour the journal
        # was last filled from the series, the last recorder read
        self._hp_wind_fill_hour: Optional[int] = None
        self._hp_wind_tried_at = 0.0
        self._hp_thermal_tried_at = 0.0
        self._floor_rc_tried_at = 0.0
        self._hp_demand_day: Optional[str] = None
        # (2026.11.28) what the last read of the thermostat's history found - for the diagnostics
        self._thermo_read: Optional[dict[str, Any]] = None
        # (2026.11.67) the hourly series the house model last learned from, for the diagnostics
        self._hp_house_data: Optional[dict[str, Any]] = None
        self._hp_demand_retry = 0.0
        # step 2's switch on the card (restored by switch.py)
        self.hp_steering_on = False
        # The forecast check (as of 2026.10.22) - accuracy_runtime.py; the
        # "Automatic safety buffer" switch sets auto_buffer_on.
        self.acc = AccuracyRuntime()
        # Problem notices in Settings > Repairs (as of 2026.10.23) - problems.py.
        self.problems = ProblemTracker(hass, entry)
        # (2026.11.64) the integration behind the price sensor reloaded when
        # the prices stay missing - price_reload.py
        self.price_reload = PriceReloader(hass, entry.title, entry.entry_id)
        # (2026.11.64) the last good price lists, used while the sensor has none - price_cache.py
        self.price_cache = pc.PriceCache()
        self.price_lists_store = Store(hass, STORAGE_VERSION, f"{DOMAIN}_{entry.entry_id}_price_lists")
        # (2026.12.16) the expected prices after the known ones - price_forecast.py
        self.price_forecast = pf.PriceForecast()
        self._price_forecast_task: Optional[asyncio.Task] = None
        self.price_forecast_store = Store(hass, STORAGE_VERSION, f"{DOMAIN}_{entry.entry_id}_price_forecast")
        # (2026.12.18) the draft plan after the known prices, only shown - concept.py
        self.concept_log = concept.Log()
        self.concept_store = Store(hass, STORAGE_VERSION, f"{DOMAIN}_{entry.entry_id}_concept")
        self._concept_failed = False
        self._concept_last: tuple[Any, Optional[dict[str, Any]]] = (None, None)
        # buy prices of the forecast (as the plans count them), from the end of the known prices
        self._later_buy: list[float] = []
        self._prices: dict[str, Any] = {"today": [], "tomorrow": [], "fault": False}
        self._price_sensor: dict[str, Any] = {}     # what the price sensor gave this cycle
        # Does the inverter follow the setpoint (as of 2026.12.24.1) - follow.py.
        self.follow = follow.Follow()
        self.balance_log = BalanceLog()             # how long balancing took (as of 2026.12.45)
        # (as of 2026.12.24.4) the inverter's measured efficiency, for the diagnostics
        self.inverter_efficiency = InverterEfficiency()
        # (as of 2026.12.40) the speed per charge and sale - pace.py; the switches set these
        self.dynamic_speed = {"charge": False, "discharge": False}
        self.try_powers = False
        self.try_to_max = False                         # up to the battery's highest speed, not the set one
        self._tried_powers: dict[str, Any] = {}         # "side:kW" -> pace.tried()
        self._efficiency_task: Optional[asyncio.Task] = None
        self._efficiency_tried = 0.0
        # Sensors that stop updating (as of 2026.10.44) - sensor_watch.py.
        self.watch = sw.SensorWatch()
        # Floor control (as of 2026.10.23) - floor_control.py; the "Floor
        # control" select on the heat pump card sets floor_mode.
        self.floor = fc.FloorRuntime()
        # (as of 2026.11.62) today's mean outdoor temperature against the heating
        # limit the day model learned: the minimum floor temperature only then
        self._floor_min_season: dict[str, Any] = {}
        self.floor_mode = fc.MODE_WATCH
        self.floor_mode_entity_id: Optional[str] = None
        # (as of 2026.12.25) the yearly capacity test - capacity_test.py; its
        # switch sets ctest.on
        self.ctest = ct.CapacityTest()
        self._ctest_kw: Optional[float] = None      # the grid setpoint sent last while it runs
        self._ctest_soc: Optional[tuple[float, float]] = None     # (time, SOC) of the last cycle
        self.auto_buffer_on = False
        self.auto_buffer_entity_id: Optional[str] = None
        self.hp_steering_entity: Any = None
        # (as of 2026.11.52) the "EV charger control" switch (switch.py) and
        # manual charging from the card (ev_manual.py): where a manual charge
        # comes from (stored), and the last button pressed (diagnostics)
        self.ev_control_on = True
        self.ev_control_entity: Any = None
        self.ev_manual_source = evm.DEFAULT_SOURCE
        self._ev_manual_last: Optional[dict[str, Any]] = None

    def control_settings(self) -> ControlSettings:
        return ControlSettings({**self.entry.data, **self.entry.options})

    def plan_enabled(self, plan: str) -> bool:
        """Whether a plan's Configure switch (CONF_ENABLE_*) is on - same
        defaults as the update cycle uses."""
        conf = {**self.entry.data, **self.entry.options}
        if plan == HP_STEERING_PLAN:
            return bool(conf.get(CONF_HP_ENABLED) and conf.get(CONF_HP_HOURLY_ENABLED) and conf.get(CONF_HP_BUFFER_ENABLED))
        if plan == FLOOR_PLAN:
            return self.floor_configured(conf)
        if plan == CAPACITY_TEST_PLAN:
            return self.ctest.on
        return bool(conf.get(plan, PLAN_ENABLED_DEFAULTS[plan]))

    def invalidate_usage_forecast(self) -> None:
        """Drop the cached usage forecast so the next cycle recomputes it.
        Called when Configure is saved: options changes don't reload the
        integration (only refresh it), so without this a switch of usage
        source - or new entities/lookback weeks - would keep showing the old
        cached forecast until the hour changed.
        """
        self._usage_forecast_cache = None
        self._usage_forecast_computed_at = None
        self._energy_dashboard_sources = None
        self._usage_history = None
        self._measured_today = None
        self._measured_today_at = None

    def request_replan(self) -> None:
        """A setting changed: on the next cycle every plan is worked out
        afresh, including a window that's already running (normally kept
        as it is until it ends). Without this, raising and lowering a
        threshold could leave a charge running that's no longer needed."""
        self._replan_requested += 1

    # -- problem notices (as of 2026.10.23) --------------------------------------
    def _report_input_problem(self, conf: dict[str, Any], now: datetime) -> None:
        """The battery SOC or the price sensor without a usable value."""
        bad: Optional[str] = None
        soc_id = conf.get(CONF_BATTERY_SOC_ENTITY)
        soc = self.hass.states.get(soc_id) if soc_id else None
        try:
            soc_ok = soc is not None and float(soc.state) == float(soc.state)
        except (TypeError, ValueError):
            soc_ok = False
        if not soc_ok:
            bad = soc_id or "battery SOC"
        price_id = conf.get(CONF_PRICE_ENTITY)
        # (2026.11.64) the sensor's lists, else the stored ones - price_cache.py
        sensor = pc.read_sensor(self.hass.states.get(price_id) if price_id else None, now)
        # (2026.12.19) and a day neither has: the real prices of the price
        # forecast's source, when that's chosen - price_forecast.real_day
        # (2026.12.20) or its prices first, and the sensor as the backup
        mode = price_source.chosen(conf.get(CONF_PRICE_FORECAST), self.hass.config.country)
        backup, main = mode == price_source.SOURCE_JEROEN, mode == price_source.SOURCE_MAIN
        self._price_sensor = sensor
        if backup and not sensor["today"] and self.price_forecast.line is not None:
            self._maybe_fetch_price_forecast(now)   # also with no prices to plan with

        def reserve(day: date) -> Optional[list[float]]:
            return self.price_forecast.real_day(
                int(dt_util.start_of_local_day(day).timestamp()), pc.day_units(day, now.tzinfo), now.tzinfo, main)

        if main:
            self._prices = self.price_cache.resolve_main(sensor, now, reserve, self.price_forecast.bare)
            self._maybe_fetch_price_forecast(now)
        else:
            self._prices = self.price_cache.resolve(sensor, now, reserve if backup else None)
        self._report_source_problem(now, main, backup)
        if self._prices["changed"]:
            self.hass.async_create_task(self.price_lists_store.async_save(self.price_cache.as_store()))
        if soc_ok and not self._prices["today"] and not main:
            bad = price_id or "price"
        self.price_reload.step(price_id, self._prices["fault"], now, self._started_at)
        # (2026.12.11) today fine, tomorrow still missing in the afternoon: reload too
        self.price_reload.step_tomorrow(price_id, bool(self._prices["today"]) and not self._prices["fault"]
                                        and (not self._prices["tomorrow"] or self.price_cache.tomorrow_source == "reserve"),
                                        now, self._started_at)
        # (2026.12.43) a sensor chosen as a power that measures something else
        wrong = not_power(self.hass, conf)
        self.problems.report("not_power", bool(wrong), now, {"entities": ", ".join(f"{e} ({unit})" for e, unit in wrong.items())})
        # (2027.1.0) the meters around the inverter contradict each other
        meters = [*(conf.get(CONF_INVERTER_AC_IN_ENTITIES) or []), *(conf.get(CONF_INVERTER_AC_OUT_ENTITIES) or []), conf.get(CONF_BATTERY_POWER_ENTITY)]
        self.problems.report("inverter_mismatch", not wrong and self.inverter_efficiency.mismatch(), now, {"entities": ", ".join(m for m in meters if m)})
        self.problems.report("input_unavailable", bad is not None, now,
                             {"entity": bad or "", "reloads": self.price_reload.attempts})
        # running on stored prices and two reloads didn't help: worth a notice
        cached_problem = bool(not main and self._prices["fault"] and self._prices["today"] and self.price_reload.failed_twice(now))
        self._prices["problem"] = cached_problem
        self._prices["known_until"] = self.price_cache.known_until(
            now, len(self._prices["today"]), len(self._prices["tomorrow"]))
        # the same with the reserve behind it: another text (2026.12.19)
        backup = backup and self.price_forecast.line is not None and self.price_forecast.error is None
        details = {
            "entity": price_id or "", "reloads": self.price_reload.attempts,
            "until": (self._prices["known_until"] or "")[:16].replace("T", " "),
        }
        self.problems.report("prices_cached", cached_problem and not backup, now, details)
        self.problems.report("prices_reserve", cached_problem and backup, now, {**details, "source": price_source.NAME})

    def _report_source_problem(self, now: datetime, main: bool, backup: bool) -> None:
        """jeroen.nl without usable data for 12 hours, and - when it's the
        price source - no prices for now at all (as of 2026.12.20)."""
        since = self.price_forecast.failing_since
        failed = since is not None and now.timestamp() - since >= price_source.FAILED_NOTICE_SECONDS
        details = {
            "source": price_source.NAME, "error": self.price_forecast.error or "?",
            "since": dt_util.as_local(dt_util.utc_from_timestamp(since)).strftime("%Y-%m-%d %H:%M") if since else "",
        }
        self.problems.report("source_failed", main and failed, now, details)
        self.problems.report("forecast_failed", backup and failed, now, details)
        self.problems.report("no_prices", main and not self._prices["today"], now, details)

    def _report_control_problem(self, now: datetime) -> None:
        """Direct control that can't send its setpoint."""
        settings = self.control_settings()
        error = self.controller.last_error
        active = bool(settings.active and self.controller.enabled and error)
        reason = ""
        if active:
            if "doesn't exist" in error:
                reason = "the entity doesn't exist (renamed or removed?)"
            elif error.endswith("is unavailable"):
                reason = "the entity is unavailable"
            else:
                reason = error.split(" failed: ", 1)[-1]
        self.problems.report("control_write_failed", active, now, {"target": settings.target or "", "reason": reason})

    # -- decision history (diagnostics, as of 2026.10.22) -----------------------
    _DECISION_KEYS = ("action", "value", "status", "error", "sending", "night_limit")

    # -- does the inverter follow the setpoint (as of 2026.12.24.1) - follow.py --
    def _follow_observation(self, conf: dict[str, Any], settings: ControlSettings, sent_w: Optional[float]) -> dict[str, Any]:
        """What was sent last (the car's share included) and what's measured
        now, all in W with + = from the grid / the battery charges."""
        def measured(entity: Optional[str], negative: bool) -> Optional[float]:
            value = _power_w(self.hass, entity)
            return None if value is None else -value if negative else value

        entity = conf.get(CONF_GRID_SETPOINT_ENTITY)
        separate = bool(entity) and entity != settings.target
        value, state = _get_float_state(self.hass, entity, default=None) if entity else None, self.hass.states.get(entity) if entity else None
        if value is not None and state is not None:
            readback = control.readback_to_watts(
                value, state.attributes.get("unit_of_measurement"), conf.get(CONF_GRID_SETPOINT_SIGN) or DEFAULT_GRID_SETPOINT_SIGN)
        else:
            readback = None if separate else self.controller.readback_power_w(settings)
        car = self._ev_offset_w > 1000
        return {
            "action": self.controller.last_action, "asked_w": sent_w, "readback_w": readback,
            "grid_w": measured(conf.get(CONF_GRID_POWER_ENTITY), conf.get(CONF_GRID_POWER_SIGN) == GRID_POWER_EXPORT_POSITIVE),
            "battery_w": measured(conf.get(CONF_BATTERY_POWER_ENTITY), conf.get(CONF_BATTERY_POWER_SIGN) == BATTERY_POWER_DISCHARGE_POSITIVE),
            "skip": self._night_loop is not None, "car": car,
            "usable": sent_w is not None and (separate or bool(conf.get(CONF_GRID_POWER_ENTITY) or conf.get(CONF_BATTERY_POWER_ENTITY))),
        }

    def _follow_step(self, conf: dict[str, Any], now: datetime, obs: dict[str, Any], soc: float, min_soc: float,
                     usage: list, card_plans: dict[str, Any], priced_units: int) -> Optional[dict[str, Any]]:
        """Never in the way of the control: an error here is only logged."""
        try:
            ts = now.timestamp()
            self.follow.keep_from = self.share.keep_from(ts)
            self.follow.step(ts, {
                **obs, "soc": soc, "min_soc": min_soc,
                "max_charge_w": float(conf.get(CONF_MAX_BATTERY_CHARGE_SPEED_KW, DEFAULT_MAX_BATTERY_CHARGE_SPEED_KW)) * 1000,
                "max_discharge_w": float(conf.get(CONF_MAX_BATTERY_DISCHARGE_SPEED_KW, DEFAULT_MAX_BATTERY_DISCHARGE_SPEED_KW)) * 1000,
                "house_w": float(usage[0] or 0.0) * 1000 if usage else 0.0,
            }, obs["usable"])
            items = [{"kind": i["kind"], "soc": i.get("soc"), "start": datetime.fromisoformat(i["start"]).timestamp(),
                      "stop": datetime.fromisoformat(i["stop"]).timestamp()} for i in card_plans.get("all") or []]
            settings = [round(float(e.native_value), 3) for k, e in sorted(self._numbers.items())
                        if e.native_value is not None and k in follow.SETTINGS]
            if self.ctest.busy:
                self.follow.forget_plan()
                return self.follow.attribute()
            self.follow.note_plan(ts, items, soc, now.toordinal() * 96 + priced_units, settings)
            return self.follow.attribute()
        except Exception:  # noqa: BLE001 - only shown
            _LOGGER.exception("ESS Manager (%s): the plan check failed", self.entry.title)
            return None

    async def async_follow_seen(self) -> None:
        self.follow.seen()
        await self.async_persist_state()
        await self.async_refresh()

    def _record_decision(self, entry: dict[str, Any]) -> None:
        """Keep `entry` when what it decides differs from the previous one;
        drop what's older than DECISION_HISTORY_HOURS."""
        if self._decisions_closed:
            return
        now = dt_util.now()
        last = self._decisions[-1] if self._decisions else None
        if last is None or any(last.get(k) != entry.get(k) for k in self._DECISION_KEYS):
            self._decisions.append({"time": now.isoformat(timespec="seconds"), **entry})
            self._save_decisions()
        self._prune_decisions(now)

    def _save_decisions(self) -> None:
        # before the restore nothing is written: that would wipe what was kept
        if self._restored and not self._decisions_pending:
            self._decisions_pending = True
            # a longer list less often: not more to write in a day than usual
            self.decision_store.async_delay_save(
                self._decisions_as_store, DECISION_SAVE_S * (1 + len(self._decisions) // DECISION_HISTORY_MAX))

    def _note_price_day(self, now: datetime, today_n: int, sell: list, buy: list, incl: Optional[list]) -> None:
        """Hold on to the prices of a day until the server has them (as of 2026.12.44): a diagnosis has today's
        and tomorrow's, so only a day without any would be missed."""
        sent, share, today = self.share.sent, self.share, now.date()
        if not share.on or share.state != SHARE_APPROVED or not sent:
            self._price_days = {}
            return
        had = dt_util.as_local(dt_util.utc_from_timestamp(sent)).date()
        oldest = max(had, today - timedelta(days=follow.KEEP_DAYS + 1))
        self._price_days = {d: v for d, v in self._price_days.items() if oldest.isoformat() < d <= today.isoformat()}
        size = pc.day_units(today, now.tzinfo)
        if had >= today or today_n not in (size, size // 4):
            return
        entry = {"start": int(dt_util.start_of_local_day(today).timestamp()), "step": 900 if today_n == size else 3600,
                 "sell": list(sell[:today_n]), "buy": list(buy[:today_n]), "incl": list(incl[:today_n]) if incl else None}
        if self._price_days.get(today.isoformat()) != entry:
            self._price_days[today.isoformat()] = entry
            self._save_decisions()

    def price_days(self) -> list[dict[str, Any]]:
        """For the diagnostics: the days before today the server hasn't had."""
        today = dt_util.now().date().isoformat()
        return [v for d, v in sorted(self._price_days.items()) if d < today]

    def _decisions_as_store(self) -> dict[str, Any]:
        self._decisions_pending = False
        return {"decisions": list(self._decisions), **({"price_days": self._price_days} if self._price_days else {})}

    def _restore_decisions(self, stored: Any, seen: Any) -> None:
        """The decisions from before a restart, in front of those since.
        After a power cut the last one didn't go on until now: `seen` is when
        the last cycle ran."""
        now = dt_util.now()
        days = stored.get("price_days") if isinstance(stored, dict) else None
        self._price_days = {d: v for d, v in days.items() if isinstance(v, dict)} if isinstance(days, dict) else {}
        kept = []
        for row in (stored.get("decisions") if isinstance(stored, dict) else None) or []:
            at = dt_util.parse_datetime(row["time"]) if isinstance(row, dict) and isinstance(row.get("time"), str) else None
            if at is not None and at.tzinfo is not None and at <= now:
                kept.append((at, row))
        if not kept:
            return
        last, row = kept[-1]
        if row.get("action") != DECISION_STOPPED:
            until = dt_util.parse_datetime(seen) if isinstance(seen, str) else None
            until = max(until, last) if until is not None and until.tzinfo is not None and until <= now else last
            kept.append((until, {"time": until.isoformat(timespec="seconds"), "action": DECISION_STOPPED, "status": "stopped without notice"}))
        self._decisions = deque([*(row for _, row in kept), *self._decisions], maxlen=self._decisions.maxlen)
        self._prune_decisions(now)

    async def async_close_decisions(self, reason: str) -> None:
        """Home Assistant stops or the integration is unloaded: nothing is
        decided until it's back, and what was decided is written now."""
        if self._decisions_closed or not self._restored:
            return
        self._record_decision({"action": DECISION_STOPPED, "status": reason})
        self._decisions_closed = True
        await self.decision_store.async_save(self._decisions_as_store())

    def reopen_decisions(self) -> None:
        self._decisions_closed = False

    def _prune_decisions(self, now: datetime) -> None:
        # the one that was going on 24 hours ago stays, however old it is: without
        # it nobody knows what was done from there to the next one
        cutoff = min(now - timedelta(hours=DECISION_HISTORY_HOURS), dt_util.utc_from_timestamp(self.share.keep_from(now.timestamp())))
        while len(self._decisions) > 1:
            ts = dt_util.parse_datetime(self._decisions[1]["time"])
            if ts is not None and ts > cutoff:
                break
            self._decisions.popleft()

    def decision_history(self) -> list[dict[str, Any]]:
        """The last 24 hours of decisions (or since the last diagnosis the
        server got), oldest first; the first is the one that was going on when
        they began."""
        self._prune_decisions(dt_util.now())
        return list(self._decisions)

    # -- wiring from number.py --------------------------------------------------
    def register_number(self, key: str, entity: Any) -> None:
        self._numbers[key] = entity

    def get_number(self, key: str, default: float = 0.0) -> float:
        entity = self._numbers.get(key)
        if entity is not None and entity.native_value is not None:
            return float(entity.native_value)
        return default

    # -- persistence --------------------------------------------------------
    async def _async_restore(self) -> None:
        self.savings.restore(await self.savings_store.async_load())
        self.price_cache.restore(await self.price_lists_store.async_load())
        self.price_forecast.restore(await self.price_forecast_store.async_load())
        self.concept_log.restore(await self.concept_store.async_load())
        prices = await self.price_store.async_load()
        if isinstance(prices, dict):
            self.price_model.restore(prices)
            self._price_incl_entity = prices.get("entity")
        data = await self.store.async_load()
        self._restore_decisions(await self.decision_store.async_load(), (data or {}).get("decided_at"))
        if data:
            self._negative_price_plan = data.get("negative_price_plan")
            self._spike_plan = data.get("spike_plan")
            self._low_charge_plan = data.get("low_charge_plan")
            self._high_discharge_plan = data.get("high_discharge_plan")
            self._full_charge_plan = data.get("full_charge_plan")
            last_full = data.get("last_full_reached")
            self._last_full_reached = dt_util.parse_datetime(last_full) if last_full else None
            # the solar mode it was in, so a forecast that stays between 0%
            # and 100% keeps it after a restart or an update (2026.10.8)
            self._last_solar_mode = data.get("solar_mode")
            self._reserve_refill = data.get("reserve_refill")
            self.ev.restore(data.get("ev"))
            self.hp.restore(data.get("hp"))
            self.acc.restore(data.get("accuracy"))
            self.floor.restore(data.get("floor"))
            self.ctest.restore(data.get("capacity_test"))
            self.follow.restore(data.get("follow"))
            self.balance_log.restore(data.get("balance_log"))
            self.inverter_efficiency.restore(data.get("inverter_efficiency"))
            self._tried_powers = dict(data.get("tried_powers") or {})
            if data.get("ev_manual_source") in evm.SOURCES:
                self.ev_manual_source = data["ev_manual_source"]
            if "solar_mode" not in data:
                # stored by a version from before 2026.10.8: take it from
                # the Solar mode sensor's history, once
                self._last_solar_mode = await self._async_recorded_solar_mode()
        else:
            # Nothing stored yet: a brand-new installation (as of v0.2.13).
            # Assume the battery has just been balanced, so the internal
            # "days since last full" clock starts at 0 and the first
            # full-charge cycle comes after the normal interval, instead of
            # the system spending its first hours on a forced full charge.
            # Existing installations always have stored data, so upgrading
            # doesn't move their clock.
            self._last_full_reached = dt_util.now()
            _LOGGER.info(
                "New ESS Manager installation: assuming the battery was just fully charged; "
                "the first full-charge balance is planned after the normal interval"
            )
        self._restored = True

    async def _async_recorded_solar_mode(self) -> Optional[str]:
        """The Solar mode sensor's last recorded Deficit/Surplus, or None."""
        try:
            entity_id = er.async_get(self.hass).async_get_entity_id(
                "sensor", DOMAIN, f"{self.entry.entry_id}_solar_mode"
            )
            if not entity_id:
                return None
            mode = await async_last_recorded_state(
                self.hass, entity_id, (forecasting.SOLAR_MODE_DEFICIT, forecasting.SOLAR_MODE_SURPLUS)
            )
        except Exception as err:  # noqa: BLE001 - the recorder is optional here; surplus is the fallback
            _LOGGER.debug("ESS Manager: no recorded solar mode (%s)", err)
            return None
        if mode:
            _LOGGER.info("ESS Manager (%s): solar mode %s taken over from the sensor's history", self.entry.title, mode)
        return mode

    def now(self) -> datetime:
        return dt_util.now()

    # -- the Victron EV charger (as of 2026.10.27) -------------------------------------
    def _victron_entities(self, device_id: Optional[str]) -> dict[str, str]:
        """The charger's Victron GX entities by role, found on its device by
        translation key (ev_charger.VICTRON_KEYS)."""
        if not device_id:
            return {}
        by_key = {v: k for k, v in evc.VICTRON_KEYS.items()}
        out: dict[str, str] = {}
        for entry in er.async_entries_for_device(er.async_get(self.hass), device_id):
            role = by_key.get(entry.translation_key or "")
            if role and not entry.disabled_by:
                out[role] = entry.entity_id
        return out

    def _zappi_entities(self, device_id: Optional[str]) -> dict[str, str]:
        """A zappi's entities of the myenergi integration by role (as of
        2026.11.21), found on its device by the end of their unique id
        (ev_charger.ZAPPI_SUFFIXES) - their names follow the zappi's name."""
        return zappi_entities(self.hass, device_id)

    def _zappi_inputs(self, conf: dict[str, Any], ents: dict[str, str], now: datetime, buy_price: list[float],
                      battery: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """The zappi in the shape the session follows (as _victron_inputs):
        its plug and charge status as Victron Status values, the power from
        the charger's own meter (the EV power sensor), and `blocked` - locked
        without "charge when locked", so it won't charge on a command."""
        plug = self.hass.states.get(ents.get("plug", ""))
        stat = self.hass.states.get(ents.get("status", ""))
        status = evc.zappi_status(plug.state if plug else None, stat.state if stat else None)
        connected = self.ev.flow is not None if status is None else status != evc.STATUS_DISCONNECTED
        notify = self._ev_notify_services(conf)
        mode_state = self.hass.states.get(ents.get("mode", ""))
        locked = self.hass.states.get(ents.get("locked", ""))
        when_locked = self.hass.states.get(ents.get("when_locked", ""))
        since = [x.last_changed for x in (plug, stat) if x is not None]
        return {
            "charger": evc.CHARGER_ZAPPI,
            "connected": connected,
            "status": status,
            "status_since": int(max(since).timestamp()) if since else None,
            "mode": mode_state.state if mode_state and mode_state.state not in ("unknown", "unavailable") else None,
            "set_current": None,
            "power_w": _power_w(self.hass, conf.get(CONF_EV_POWER_ENTITY)),
            "blocked": bool(locked and locked.state == "on" and when_locked and when_locked.state == "off"),
            "entry_id": self.entry.entry_id,
            "language": evn.lang(self.hass.config.language),
            "notify": bool(notify),
            "notify_services": notify,
            "auto": self.ev_auto(),
            "prices": list(buy_price),
            "battery": battery,
            "price_start": int(units.local_midnight(now).timestamp()),
        }

    def _victron_inputs(self, conf: dict[str, Any], ents: dict[str, str], now: datetime, buy_price: list[float],
                        battery: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        status_state = self.hass.states.get(ents.get("status", ""))
        status = status_state.state if status_state and status_state.state not in ("unknown", "unavailable") else None
        # A car is plugged in when the charger's Status isn't "disconnected".
        # Not its "Connected" entity (as of 2026.10.30): that's whether the
        # charger itself is connected to the GX, not the car - with it a car
        # was never seen as unplugged.
        if status is None:
            # the charger can't be read: keep what we had (no false unplug)
            connected = self.ev.flow is not None
        else:
            connected = status != evc.STATUS_DISCONNECTED
        notify = self._ev_notify_services(conf)
        mode_state = self.hass.states.get(ents.get("mode", ""))
        current_state = self.hass.states.get(ents.get("current", ""))
        charge_state = self.hass.states.get(ents.get("charge", ""))
        return {
            "connected": connected,
            "status": status,
            # when the Status last changed: the unplug time for the log
            "status_since": int(status_state.last_changed.timestamp()) if status_state is not None else None,
            "mode": mode_state.state if mode_state and mode_state.state not in ("unknown", "unavailable") else None,
            "set_current": _float_state(current_state) if current_state is not None else None,
            # start/stop on the charger (as of 2026.12.22): stopped there by hand is no slow car
            "charge_on": {"on": True, "off": False}.get(charge_state.state) if charge_state is not None else None,
            "power_w": _power_w(self.hass, ents.get("power")),
            "entry_id": self.entry.entry_id,
            "language": evn.lang(self.hass.config.language),
            "notify": bool(notify),
            "notify_services": notify,
            "auto": self.ev_auto(),
            "prices": list(buy_price),
            # what the house battery can give a "full by" charge (as of 2026.11.4)
            "battery": battery,
            "price_start": int(units.local_midnight(now).timestamp()),
        }

    def _ev_notify_services(self, conf: dict[str, Any]) -> list[str]:
        """The phones for an own charger's EV notifications - none while the
        charger is driven by hand (as of 2026.11.52)."""
        if not self.ev_auto():
            return []
        return [s for s in (conf.get(CONF_EV_NOTIFY) or []) if self.hass.services.has_service("notify", s)]

    def ev_auto(self, settings: Optional[ControlSettings] = None) -> bool:
        """Whether ESS Manager drives the EV charger now (as of 2026.11.52):
        the "EV charger control" switch on, and - with direct control - the
        Automatic control switch on too."""
        settings = settings or self.control_settings()
        return bool(self.ev_control_on) and not (settings.active and not self.controller.enabled)

    def ev_battery_steered(self, settings: Optional[ControlSettings] = None) -> bool:
        """Whether the battery's setpoint is sent (so a manual charge can be
        kept out of the battery)."""
        settings = settings or self.control_settings()
        return bool(settings.active and self.controller.enabled)

    def _ev_notify_ctx(self, conf: dict[str, Any]) -> dict[str, Any]:
        """The phones to ask on without the Victron charger (as of 2026.10.37):
        only the 09:00 question about today's sessions."""
        notify = [s for s in (conf.get(CONF_EV_NOTIFY) or []) if self.hass.services.has_service("notify", s)]
        return {"entry_id": self.entry.entry_id, "language": evn.lang(self.hass.config.language),
                "notify": bool(notify), "notify_services": notify}

    def _ev_charge_offset_kw(self, conf: dict[str, Any], action: str) -> float:
        """A charger without Victron (as of 2026.10.40): while the house
        battery charges from the grid, what the car takes now (kW, measured)
        - added to the grid setpoint, so the battery charges at the planned
        speed (also the night speed) instead of feeding the car."""
        if not conf.get(CONF_EV_ENABLED) or conf.get(CONF_EV_CHARGER) in (EV_CHARGER_VICTRON, EV_CHARGER_ZAPPI):
            return 0.0
        if action not in (control.ACTION_CHARGE, control.ACTION_NEGATIVE_PRICE_CHARGE):
            return 0.0
        power_w = _power_w(self.hass, conf.get(CONF_EV_POWER_ENTITY))
        if not power_w or power_w <= 0:
            return 0.0
        return round(power_w / 1000.0, 1)

    def _log_balancing(self, now: datetime, soc: float, volts: Optional[float], diff_mv: Optional[float], target: float) -> None:
        plan = self._full_charge_plan or {}
        try:
            self.balance_log.step(
                now.timestamp(), soc, volts, None if diff_mv is None or diff_mv >= 999 else diff_mv, target, plans.BALANCE_THRESHOLD_MV,
                bool(plan.get("active") and plan.get("phase") == "holding") or self._balance_hold, bool(plan.get("timed_out")))
        except Exception:  # noqa: BLE001 - only for the diagnostics
            _LOGGER.exception("ESS Manager (%s): keeping how the cells balance failed", self.entry.title)

    def _balance_hold_step(self, status: str, action: str, soc_percent: float, setpoint_w: float,
                           charge_speed_kw: float) -> tuple[str, str]:
        """(as of 2026.12.2) see the call: a house-from-the-grid stretch that
        starts right as a charge ends with the battery full becomes a
        balancing hold (charge setpoint on) until the stretch ends."""
        prev_action = self._last_plan_action
        self._last_plan_action = action
        if action != control.ACTION_GRID_USE:
            self._balance_hold = False
            return status, action
        if prev_action == control.ACTION_CHARGE and soc_percent >= plans.BALANCE_HOLD_SOC:
            self._balance_hold = True
        if not self._balance_hold:
            return status, action
        engaged = setpoint_w >= charge_speed_kw * 1000 * 0.5
        return ("Actief" if engaged else "Start charge"), control.ACTION_CHARGE

    def _grid_use_setpoint_kw(self, conf: dict[str, Any], control_settings: ControlSettings) -> float:
        """The house from the grid (as of 2026.10.41): last minute's grid
        setpoint plus what the battery discharges now (minus what it charges)
        - so it settles where the battery is at 0 W. Never below the idle
        value (the battery isn't sold) nor above GRID_USE_MAX_KW; solar left
        over still charges the battery, the setpoint then drops back to idle.
        0 (idle) without a battery power reading."""
        idle_kw = control_settings.idle_power_w / 1000.0
        power_w = _power_w(self.hass, conf.get(CONF_BATTERY_POWER_ENTITY))
        if power_w is None:
            self._grid_use_kw = None
            return 0.0
        discharge_w = power_w if conf.get(CONF_BATTERY_POWER_SIGN) == BATTERY_POWER_DISCHARGE_POSITIVE else -power_w
        value = self._grid_use_kw if self._grid_use_kw is not None else idle_kw
        self._grid_use_kw = self._loop_next(control_settings, value, discharge_w, idle_kw, GRID_USE_MAX_KW)
        self._watch_loop_step(conf, value, self._grid_use_kw, power_w)
        return self._grid_use_kw

    def _watch_loop_step(self, conf: dict[str, Any], before_kw: float, after_kw: float, power_w: float) -> None:
        """Tell the frozen-sensor check about a loop step (2026.10.44)."""
        entity = conf.get(CONF_BATTERY_POWER_ENTITY)
        self.watch.loop_step(entity, before_kw, after_kw, power_w, _report_times(self.hass, entity)[0])

    def _frozen_sensors(self, conf: dict[str, Any], steering: bool) -> list[str]:
        """The sensors that stopped updating (as of 2026.10.44): the battery
        SOC always, the battery's power while the setpoint follows it."""
        now_ts = dt_util.utcnow().timestamp()
        frozen = []
        soc = conf.get(CONF_BATTERY_SOC_ENTITY)
        if self.watch.stale(soc, *_report_times(self.hass, soc), now_ts, sw.SOC_STALE_S):
            frozen.append(soc)
        power = conf.get(CONF_BATTERY_POWER_ENTITY)
        if steering and power:
            power_w = _power_w(self.hass, power)
            stale = self.watch.stale(power, *_report_times(self.hass, power), now_ts, sw.POWER_STALE_S)
            if self.watch.stuck(power, power_w) or stale:
                frozen.append(power)
        return frozen

    def _setpoint_step_kw(self, control_settings: ControlSettings) -> Optional[float]:
        """The setpoint entity's own step in kW (as of 2026.10.43): its
        `step` attribute in the control unit (W or kW); None without one."""
        state = self.hass.states.get(control_settings.target) if control_settings.target else None
        step = _float_or(state.attributes.get("step"), 0.0) if state is not None else 0.0
        if not step or step <= 0 or not math.isfinite(step):
            return None
        return step / 1000.0 if control_settings.unit == control.UNIT_W else step

    def _loop_next(self, control_settings: ControlSettings, value: float, correction_w: float,
                   lo_kw: float, hi_kw: float) -> float:
        """One step of the setpoint following the battery (as of 2026.10.43
        aware of the entity's step): `correction_w` more (or less) is needed.
        A deviation within the dead band - GRID_USE_DEADBAND_W, or half a step
        when that's more - is left; otherwise LOOP_GAIN of it, at least one
        whole step, rounded to the step. So an entity in whole kW settles on
        the nearest kW instead of jumping between two."""
        step = self._setpoint_step_kw(control_settings)
        band_w = max(GRID_USE_DEADBAND_W, (step or 0.0) * 500.0)
        if abs(correction_w) > band_w:
            delta = LOOP_GAIN * correction_w / 1000.0
            if step and abs(delta) < step:
                delta = math.copysign(step, delta)
            value += delta
            if step:
                value = round(value / step) * step
        return round(min(max(value, lo_kw), hi_kw), 3)

    async def async_fast_control(self) -> None:
        """The fast loop, with its time on the main loop (as of 2026.12.24.2)
        - nothing to follow: nothing to time."""
        if self._fast:
            await self._loop_fast.run(self._async_fast_control())

    async def _async_fast_control(self) -> None:
        """The fast loop (as of 2026.10.41, every FAST_LOOP_SECONDS): while
        the house is taken from the grid or solar is exported, the grid
        setpoint follows the battery's power between the minute cycles.
        Nothing else is worked out; the next cycle decides whether it goes
        on."""
        fast = self._fast
        if not fast or dt_util.utcnow().timestamp() - self._loop_ts < FAST_LOOP_MIN_GAP_S:
            return
        settings = self.control_settings()
        if not settings.active or not self.controller.enabled:
            return
        extra_kw = 0.0
        if fast["action"] == control.ACTION_CAPACITY_TEST:
            # (as of 2026.12.25) the lowest cell is watched here too; at the
            # end the next cycle decides what comes after it
            if not self._ctest_sample(fast["conf"], dt_util.now()):
                self._fast = None
                await self.controller.async_apply(settings, control.ACTION_IDLE, 0.0, "Standby")
                await self.async_refresh()
                return
            power_kw = self._ctest_setpoint_kw(fast["conf"], settings)
        elif fast.get("night"):
            power_kw, extra_kw = self._night_battery_kw(fast["conf"], settings, fast["action"], fast["night"]["base_kw"],
                                                        fast["night"]["discharge_kw"], fast["night"].get("limits"))
        elif fast["action"] == control.ACTION_GRID_USE:
            power_kw = self._grid_use_setpoint_kw(fast["conf"], settings)
        else:
            power_kw = self._solar_export_setpoint_kw(fast["conf"], settings, fast["export_target_w"])
        self._loop_ts = dt_util.utcnow().timestamp()
        # the battery's power stopped updating (as of 2026.10.44): idle
        # until the next cycle, which shows Standby until it lives again
        frozen = self._frozen_sensors(fast["conf"], True)
        if frozen:
            self._fast = None
            self._grid_use_kw = self._export_kw = self._ctest_kw = None
            self._night_loop = None
            self.watch.leave_loop(fast["conf"].get(CONF_BATTERY_POWER_ENTITY))
            self.problems.report("sensor_frozen", True, dt_util.now(), {"entity": ", ".join(frozen)})
            await self.controller.async_apply(settings, control.ACTION_IDLE, 0.0, "Standby")
            return
        await self.controller.async_apply(settings, fast["action"], power_kw, fast["status"],
                                          offset_kw=fast["offset_kw"] + extra_kw)

    def _other_plan_now(self, unit: int) -> bool:
        """Whether the charge or sale now is the full charge's, the negative
        price plan's or the spike plan's: those keep their own speed."""
        full, neg, spike = self._full_charge_plan or {}, self._negative_price_plan or {}, self._spike_plan or {}
        return bool((full.get("active") and full.get("phase") in ("charging", "holding"))
                    or (neg.get("active") and unit < neg.get("charge_end_unit", -1))
                    or (spike.get("active") and spike.get("charge_start_unit", -1) <= unit < spike.get("charge_end_unit", -1)))

    def _night_battery_kw(self, conf: dict[str, Any], control_settings: ControlSettings, action: str,
                          base_kw: float, discharge_limit_kw: float,
                          limits: Optional[tuple[float, float]] = None) -> tuple[float, float]:
        """The night limit on the battery (as of 2026.11.22): (setpoint kW,
        extra kW on top of idle) so the battery's measured power stays at the
        night speeds - the limits as if they were the inverter's own, held
        by ESS Manager. A charge: the battery charges at `base_kw` (the night
        charge speed or less), the house comes from the grid on top. A sale:
        the battery gives `base_kw` (negative), the house's part first, the
        rest to the grid. Idle: the battery covers the house up to the night
        discharge speed, the grid the rest (and back to idle when it's less).
        `limits` (as of 2026.12.40): the lowest and highest grid setpoint, for
        a charge or sale slower than the set speed (pace.py).
        Each step like the house from the grid (_loop_next). Without a
        battery power reading: the old meaning (`base_kw` as the setpoint)."""
        power_w = _power_w(self.hass, conf.get(CONF_BATTERY_POWER_ENTITY))
        idle_kw = control_settings.idle_power_w / 1000.0
        if power_w is None:
            self._night_loop = None
            return base_kw, 0.0
        charge_w = -power_w if conf.get(CONF_BATTERY_POWER_SIGN) == BATTERY_POWER_DISCHARGE_POSITIVE else power_w
        last = self._night_loop if (self._night_loop or {}).get("action") == action else None
        if action in (control.ACTION_CHARGE, control.ACTION_NEGATIVE_PRICE_CHARGE, control.ACTION_DISCHARGE,
                      control.ACTION_SPIKE_DISCHARGE) and base_kw != 0:
            value = last["kw"] if last else base_kw
            lo_kw, hi_kw = limits or (-GRID_USE_MAX_KW, GRID_USE_MAX_KW)
            value = self._loop_next(control_settings, value, base_kw * 1000.0 - charge_w, lo_kw, hi_kw)
            self._night_loop = {"action": action, "kw": value}
            self._watch_loop_step(conf, last["kw"] if last else base_kw, value, power_w)
            return value, 0.0
        # idle (and anything else): only the battery's discharge above the limit comes from the grid
        before = idle_kw + (last["extra"] if last else 0.0)
        limit_w = max(discharge_limit_kw, 0.0) * 1000.0
        value = self._loop_next(control_settings, before, (-charge_w) - limit_w, idle_kw, GRID_USE_MAX_KW)
        extra = round(max(value - idle_kw, 0.0), 3)
        self._night_loop = {"action": action, "kw": 0.0, "extra": extra}
        return base_kw, extra

    # -- the yearly capacity test (as of 2026.12.25) - capacity_test.py ---------------
    def _ctest_missing(self, conf: dict[str, Any]) -> Optional[str]:
        """What the test can't do without: the lowest cell voltage, the
        battery's power and direct control."""
        if not conf.get(CONF_LOW_CELL_VOLTAGE_ENTITY):
            return "cell"
        if not conf.get(CONF_BATTERY_POWER_ENTITY) or wrong_unit(self.hass, conf[CONF_BATTERY_POWER_ENTITY]):
            return "power"
        return None if self.control_settings().active else "control"

    def _ctest_volts(self) -> tuple[float, float]:
        """(stop, cut-off) voltage of the lowest cell."""
        cutoff = self.get_number(NUM_TEST_CUTOFF_V, ct.DEFAULT_CUTOFF_V)
        return max(self.get_number(NUM_TEST_STOP_V, ct.DEFAULT_CUTOFF_V + ct.STOP_ABOVE_CUTOFF_V),
                   cutoff + ct.MIN_ABOVE_CUTOFF_V), cutoff

    def _ctest_power_kw(self, conf: dict[str, Any]) -> float:
        return min(self.get_number(NUM_TEST_POWER_KW, ct.DEFAULT_POWER_KW),
                   float(conf.get(CONF_MAX_BATTERY_DISCHARGE_SPEED_KW, DEFAULT_MAX_BATTERY_DISCHARGE_SPEED_KW)))

    def _ctest_target_kw(self, conf: dict[str, Any]) -> float:
        """What the battery gives now, within the night limit."""
        kw = self.ctest.target_kw(self._ctest_power_kw(conf))
        if conf.get(CONF_NIGHT_LIMIT_ENABLED) and forecasting.is_night_hour(dt_util.now().hour):
            kw = min(kw, max(float(conf.get(CONF_NIGHT_DISCHARGE_SPEED_KW, DEFAULT_NIGHT_DISCHARGE_SPEED_KW)), 0.1))
        return kw

    def _discharge_w(self, conf: dict[str, Any]) -> Optional[float]:
        """The battery's measured power, + = giving."""
        power_w = _power_w(self.hass, conf.get(CONF_BATTERY_POWER_ENTITY))
        if power_w is None:
            return None
        return power_w if conf.get(CONF_BATTERY_POWER_SIGN) == BATTERY_POWER_DISCHARGE_POSITIVE else -power_w

    def _ctest_setpoint_kw(self, conf: dict[str, Any], control_settings: ControlSettings) -> float:
        """The grid setpoint at which the battery gives the test's power."""
        target_kw = self._ctest_target_kw(conf)
        discharge_w = self._discharge_w(conf)
        if discharge_w is None:
            return self._ctest_kw if self._ctest_kw is not None else -target_kw
        before = self._ctest_kw if self._ctest_kw is not None else -target_kw
        self._ctest_kw = self._loop_next(control_settings, before, discharge_w - target_kw * 1000.0,
                                         -GRID_USE_MAX_KW, GRID_USE_MAX_KW)
        self._watch_loop_step(conf, before, self._ctest_kw, -discharge_w)
        return self._ctest_kw

    def _ctest_sample(self, conf: dict[str, Any], now: datetime) -> bool:
        """One reading of the test; True while it goes on."""
        cell = conf.get(CONF_LOW_CELL_VOLTAGE_ENTITY)
        stop_v, cutoff_v = self._ctest_volts()
        return self.ctest.sample(
            now, _state_in_unit(self.hass, cell, ("mV",), 0.001), _report_times(self.hass, cell)[0],
            _get_float_state(self.hass, conf.get(CONF_BATTERY_SOC_ENTITY), default=None),
            self._discharge_w(conf), self._ctest_target_kw(conf) / max(self.ctest.target_kw(1.0), 0.01), stop_v, cutoff_v)

    def _capacity_test_step(
        self, conf: dict[str, Any], now: datetime, inp: dict[str, Any], sun: list, solar_attrs: list, raw_soc: float,
        set_capacity: float, low_kwh: float, reserve_now: float, settings: ControlSettings,
        card_plans: Optional[dict[str, Any]], frozen: bool,
    ) -> tuple[Optional[str], list[float], dict[str, Any]]:
        """One cycle of the test: ("running" / "refill" / None, the forecast
        with the test in it, the card's attribute)."""
        test = self.ctest
        missing = self._ctest_missing(conf)
        steering = settings.active and self.controller.enabled
        discharge_w = self._discharge_w(conf)
        # after the SmartShunt was changed: does it count with the new capacity?
        last, self._ctest_soc = self._ctest_soc, (now.timestamp(), raw_soc)
        if test.check and last and discharge_w and discharge_w > 100 and 0 < now.timestamp() - last[0] < 180:
            test.check_step(discharge_w * (now.timestamp() - last[0]) / 3.6e6, max(last[1] - raw_soc, 0.0))
        levels = inp["levels"]
        started = False
        if test.running:
            test.run["refill_ok"] = reserve_now <= ct.NEED_TOLERANCE_KWH
            if missing or not steering:
                test._abort(now, "control_off")
            elif frozen:
                test._abort(now, "sensor")
            else:
                self._ctest_sample(conf, now)
            if not test.running:
                self.request_replan()
        elif not test.busy:
            if test.on and not missing:
                plan = {**inp, "low": ct.careful_net(inp["net"], sun, forecasting.solar_p10_forecast(solar_attrs, now, FORECAST_HOURS)),
                        "full_at": test.full_at, "busy": [
                            (dt_util.parse_datetime(i["start"]).timestamp(), dt_util.parse_datetime(i["stop"]).timestamp())
                            for i in (card_plans or {}).get("all") or []
                            if i["kind"] in ("charge", "full_charge", "balancing", "spike_charge", "spike_sell")]}
                cell_v = _state_in_unit(self.hass, conf.get(CONF_LOW_CELL_VOLTAGE_ENTITY), ("mV",), 0.001)
                blocked = ("no_control" if not steering
                           else "sensor" if frozen or cell_v is None or discharge_w is None else None)
                started = test.look(plan, now, blocked)
            else:
                plan = None
                test.look(None, now)
            if started:
                _LOGGER.info("ESS Manager (%s): the capacity test starts at %s %%", self.entry.title, raw_soc)
                self._ctest_kw = None
                self._ctest_sample(conf, now)
                self.request_replan()
            elif plan and test.found and test.found["state"] == "allowed":
                levels = ct.overlay(levels, inp, test.found["start"], test.found["end"])
        if test.running:
            hours = inp["level_now"] / max(self._ctest_target_kw(conf), 0.1)
            test.run["end"] = int(now.timestamp() + hours * 3600)
            levels = ct.overlay(levels, inp, now.timestamp(), test.run["end"])
        was_refilling = test.phase == "refill" and steering
        refilling = test.refill(now, inp["level_now"], max(low_kwh, 0.1 * inp["capacity"]))
        if was_refilling and not refilling:
            self.request_replan()
        state = "running" if test.running else "refill" if refilling and steering and not missing else None
        return state, levels, test.attribute(now, set_capacity, round(raw_soc, 1), missing, self._ctest_volts()[0])

    def set_capacity_test(self, on: bool) -> None:
        """The switch; off during a test stops it, without an outcome."""
        self.ctest.on = on
        if not on:
            if self.ctest.running:
                self.ctest.stop(dt_util.now(), "switched_off")
            self.ctest.phase, self.ctest.run = None, {}
            self.ctest.message = self.ctest.asked = self.ctest.skip_until = None
            self.request_replan()

    def _ctt(self, key: str, **values: Any) -> str:
        return ctt.t(self.hass.config.language, key, **values)

    def check_capacity_test(self) -> None:
        """Switching it on needs its sensors."""
        missing = self._ctest_missing({**self.entry.data, **self.entry.options})
        if missing:
            raise ServiceValidationError(self._ctt(f"missing_{missing}"))

    def check_number(self, key: str, value: float) -> None:
        if key == NUM_TEST_STOP_V:
            cutoff = self.get_number(NUM_TEST_CUTOFF_V, ct.DEFAULT_CUTOFF_V)
            if not ct.stop_allowed(value, cutoff):
                raise ServiceValidationError(self._ctt(
                    "too_close", cutoff=ctt.num(cutoff, self.hass.config.language, 2),
                    least=ctt.num(cutoff + ct.MIN_ABOVE_CUTOFF_V, self.hass.config.language, 2)))

    def number_changed(self, key: str, value: float) -> None:
        """Another cut-off voltage: the stop voltage proposed for it."""
        entity = self._numbers.get(NUM_TEST_STOP_V)
        if key == NUM_TEST_CUTOFF_V and entity is not None:
            entity.set_by_coordinator(round(value + ct.STOP_ABOVE_CUTOFF_V, 2))

    async def async_capacity_test_action(self, what: str, day: Optional[str] = None) -> None:
        """A button of the test, on the card or on the phone."""
        test, now = self.ctest, dt_util.now()
        entity = self._numbers.get(NUM_BATTERY_CAPACITY_KWH)
        set_kwh = self.get_number(NUM_BATTERY_CAPACITY_KWH, 30.0)
        done = True
        if what == ct.ALLOW:
            done = test.allow(day)
        elif what == ct.SKIP:
            done = test.skip(now, day)
        elif what == ct.STOP:
            done = test.stop(now)
        elif what == ct.HIDE:
            test.hide()
        elif what == ct.SHOW:
            done = test.show_again()
        elif what in (ct.ADJUSTED, ct.UNDO) and entity is not None:
            raw = _get_float_state(self.hass, self.entry.options.get(CONF_BATTERY_SOC_ENTITY)
                                   or self.entry.data.get(CONF_BATTERY_SOC_ENTITY), default=None)
            value = test.adjusted(set_kwh, raw, now) if what == ct.ADJUSTED else test.undone(now)
            done = value is not None
            if done:
                entity.set_by_coordinator(value)
        if not done:
            raise ServiceValidationError(self._ctt("nothing"))
        _LOGGER.info("ESS Manager (%s): capacity test - %s", self.entry.title, what)
        self.request_replan()
        await self.async_persist_state()
        await self.async_refresh()

    async def async_capacity_test_reply(self, action: str) -> None:
        """A tap on a button of its message on the phone."""
        parsed = ctt.parse_action(action)
        if parsed is None or parsed[0] != self.entry.entry_id:
            return
        try:
            await self.async_capacity_test_action(parsed[2], parsed[1])
        except ServiceValidationError:
            _LOGGER.info("ESS Manager (%s): the capacity test's question was no longer open", self.entry.title)

    async def _async_ctest_send(self) -> None:
        """The test's messages: on the phones chosen for it, else the EV
        charger's, else as a notification in Home Assistant."""
        outbox, self.ctest.outbox = self.ctest.outbox, []
        if not outbox:
            return
        conf = {**self.entry.data, **self.entry.options}
        lang = self.hass.config.language
        phones = [s for s in (conf.get(CONF_CAPACITY_TEST_NOTIFY) or conf.get(CONF_EV_NOTIFY) or [])
                  if self.hass.services.has_service("notify", s)]
        set_kwh = self.get_number(NUM_BATTERY_CAPACITY_KWH, 30.0)
        for item in outbox:
            kind, actions = item["kind"], None
            if kind == ct.ASK:
                def clock(ts: int) -> str:
                    return dt_util.as_local(dt_util.utc_from_timestamp(ts)).strftime("%H:%M")
                today = item["day"] == dt_util.now().date().isoformat()
                text = self._ctt("ask_today" if today else "ask", start=clock(item["start"]), end=clock(item["end"]),
                                 gain=f"€ {ctt.num(item['gain'] or 0.0, lang, 2)}")
                actions = [{"action": ctt.action_id(self.entry.entry_id, item["day"], w), "title": self._ctt(w)}
                           for w in (ct.ALLOW, ct.SKIP)]
            elif kind == "result":
                text = self._ctt("result" if self.ctest.empty else "result_ok", **(
                    {"empty": ctt.num(item["empty"], lang), "capacity": ctt.num(self.ctest.capacity(set_kwh), lang)}
                    if self.ctest.empty else {}), was=ctt.num(set_kwh, lang))
            elif kind == "odd":
                text = self._ctt("odd", empty=ctt.num(item["empty"], lang))
            elif kind == "mismatch":
                text = self._ctt("mismatch")
            else:
                text = self._ctt(kind, reason=self._ctt(item["reason"]))
            try:
                if phones:
                    data: dict[str, Any] = {"tag": ctt.TAG, "group": ctt.TAG}
                    if actions:
                        data["actions"] = actions
                    for service in phones:
                        await self.hass.services.async_call(
                            "notify", service, {"title": self._ctt("title"), "message": text, "data": data}, blocking=False)
                else:
                    persistent_notification.async_create(
                        self.hass, text, f"ESS Manager: {self._ctt('title')}", f"{ctt.TAG}_{self.entry.entry_id}")
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("ESS Manager (%s): the capacity test's message failed: %s", self.entry.title, err)

    def _solar_export_setpoint_kw(self, conf: dict[str, Any], control_settings: ControlSettings, battery_w: float) -> float:
        """Solar export (as of 2026.10.41): last minute's grid setpoint minus
        what the battery charges above `battery_w` (plus what it's short), so
        it settles where the battery charges at `battery_w` and the rest of
        the solar goes to the grid. Never above the idle value - nothing is
        bought for it: with less solar than that the battery simply takes
        what there is - nor below -GRID_USE_MAX_KW. 0 (idle) without a
        battery power reading."""
        idle_kw = control_settings.idle_power_w / 1000.0
        power_w = _power_w(self.hass, conf.get(CONF_BATTERY_POWER_ENTITY))
        if power_w is None:
            self._export_kw = None
            return 0.0
        charge_w = -power_w if conf.get(CONF_BATTERY_POWER_SIGN) == BATTERY_POWER_DISCHARGE_POSITIVE else power_w
        value = self._export_kw if self._export_kw is not None else idle_kw
        self._export_kw = self._loop_next(control_settings, value, battery_w - charge_w, -GRID_USE_MAX_KW, idle_kw)
        self._watch_loop_step(conf, value, self._export_kw, power_w)
        return self._export_kw

    def _charge_until(self, conf: dict[str, Any], action: str, card_plans: Optional[dict[str, Any]],
                      control_settings: ControlSettings) -> Optional[float]:
        """Until when the running grid charge goes on (epoch), for a charger
        without Victron whose car the setpoint covers meanwhile (2026.10.40);
        None when not charging, or without direct control."""
        if not conf.get(CONF_EV_ENABLED) or conf.get(CONF_EV_CHARGER) in (EV_CHARGER_VICTRON, EV_CHARGER_ZAPPI):
            return None
        if action not in (control.ACTION_CHARGE, control.ACTION_NEGATIVE_PRICE_CHARGE):
            return None
        if not (control_settings.active and self.controller.enabled):
            return None
        buy = (card_plans or {}).get("buy") or {}
        stop = dt_util.parse_datetime(buy["stop"]) if buy.get("started") and buy.get("stop") else None
        return stop.timestamp() if stop else None

    def _ev_grid_offset_kw(self, victron: dict[str, Any], ents: dict[str, str], now: datetime) -> float:
        """What the car takes now (kW) when it's in a grid window, else 0."""
        flow = self.ev.flow
        if not flow or flow.get("done") or not evc.in_windows(int(now.timestamp()), flow.get("windows") or []):
            return 0.0
        power_w = _power_w(self.hass, ents.get("power") or victron.get("power_entity"))
        if not power_w or power_w <= 0:
            return 0.0
        return round(power_w / 1000.0, 1)

    async def _async_zappi(self, conf: dict[str, Any], ents: dict[str, str], now: datetime,
                           control_settings: ControlSettings) -> None:
        """Drive a zappi (as of 2026.11.21): the charge mode the plugged-in
        car's plan says (ev_charger.zappi_mode) - Fast or Eco in a planned or
        chosen charge, Stopped otherwise (as of 2026.11.31; Eco+ before);
        Stopped once after unplugging. As with the Victron, a mode is sent when
        the plan's mode changes, not again while it stays the same (a change in
        the myenergi app is left alone meanwhile) - once the zappi has shown it;
        until then it's sent again every ZAPPI_RETRY_S (as of 2026.11.30). Each command's delay until
        the meter follows goes into the diagnostics."""
        self._zappi_follow(conf)
        min_a = float(conf.get(CONF_EV_MIN_CURRENT, DEFAULT_EV_MIN_CURRENT))
        target = evc.charger_target(self.ev.flow, int(now.timestamp()), min_a,
                                    float(conf.get(CONF_EV_MAX_CURRENT, DEFAULT_EV_MAX_CURRENT)))
        flow = self.ev.flow
        if flow is not None:
            self._zappi_rest_applied = {}       # a car plugged in: the next unplugging sends Stopped afresh
        mode = evc.zappi_mode(target, (flow or {}).get("choice"), min_a,
                              float(conf.get(CONF_EV_MAX_CURRENT, DEFAULT_EV_MAX_CURRENT)))
        resting = False
        if mode is None and flow is None and self.ev.rest_charger:
            mode = evc.ZAPPI_REST
            resting = True
        self._ev_target = {"mode": mode, "why": (target or {}).get("why") or ("unplugged" if resting else None)} if mode else None
        if mode is None or not self.ev_auto(control_settings):
            return
        # (as of 2026.11.30) what was sent and whether the zappi took it on: a
        # mode counts as applied ("zappi_ok") only once the zappi shows it - up
        # to then it's sent again every ZAPPI_RETRY_S (live: a Fast sent at
        # plug-in never arrived, and was taken for a change in the app). Once
        # it showed it, a change in the app is left alone as before.
        if flow is not None:
            applied: dict[str, Any] = flow.setdefault("applied", {})
        else:
            applied = self._zappi_rest_applied
        entity_id = ents.get("mode")
        state = self.hass.states.get(entity_id or "")
        if state is None or mode not in (state.attributes.get("options") or [mode]):
            return
        why = (target or {}).get("why") or "unplugged"
        sent = applied.get("zappi_sent") if (applied.get("zappi_sent") or {}).get("mode") == mode else None
        now_ts = dt_util.utcnow().timestamp()
        pending = False
        if applied.get("zappi_ok") == mode:
            pass
        elif state.state == mode:
            applied["zappi_ok"] = mode
            applied.pop("zappi_sent", None)
        elif sent is not None and now_ts - float(sent.get("at") or 0) < ZAPPI_RETRY_S:
            pending = True                       # sent: waiting for the zappi to show it
        elif sent is not None and int(sent.get("tries") or 0) >= ZAPPI_TRIES:
            # given up: left as it is (a warning once)
            message = f"EV charger: the zappi didn't take on {mode} after {ZAPPI_TRIES} tries (it shows {state.state})"
            if message != self._ev_error:
                _LOGGER.warning("ESS Manager (%s): %s", self.entry.title, message)
            self._ev_error = message
            applied["zappi_ok"] = mode
        else:
            pending = True
            tries = int((sent or {}).get("tries") or 0) + 1
            try:
                await asyncio.wait_for(self.hass.services.async_call(
                    "select", "select_option", {"entity_id": entity_id, "option": mode}, blocking=True), 20)
            except Exception as err:  # noqa: BLE001 - a failed write must not fail the cycle
                message = f"EV charger: select.select_option on {entity_id} failed: {type(err).__name__}: {err}"
                if message != self._ev_error:
                    _LOGGER.warning("ESS Manager (%s): %s", self.entry.title, message)
                self._ev_error = message
                applied["zappi_sent"] = {"mode": mode, "at": now_ts, "tries": tries}
            else:
                applied["zappi_sent"] = {"mode": mode, "at": now_ts, "tries": tries}
                self._ev_error = None
                self._zappi_sent(conf, mode, state.state, why if tries == 1 else f"{why} (try {tries})")
                _LOGGER.info("ESS Manager (%s): zappi %s -> %s (%s%s)", self.entry.title, state.state, mode, why,
                             "" if tries == 1 else f", try {tries}")
        if resting and not pending:
            self.ev.rest_charger = False

    def _zappi_sent(self, conf: dict[str, Any], mode: str, before: Optional[str], why: str) -> None:
        power = _power_w(self.hass, conf.get(CONF_EV_POWER_ENTITY))
        entry = {"at": dt_util.now().isoformat(timespec="seconds"), "from": before, "to": mode, "why": why,
                 "power_before_w": round(power) if power is not None else None, "response_s": None, "power_after_w": None}
        self._ev_cmds = (self._ev_cmds + [entry])[-ZAPPI_CMD_KEEP:]
        self._ev_cmd_wait = {"entry": entry, "t": dt_util.utcnow().timestamp(), "p0": power or 0.0, "mode": mode}

    def _zappi_follow(self, conf: dict[str, Any]) -> None:
        """Whether the meter followed the last command: off -> under
        CHARGING_W; on -> ZAPPI_FOLLOW_W more (or less, Fast to Eco) than
        before. Given up after ZAPPI_FOLLOW_MAX_S (the car may be full)."""
        wait = self._ev_cmd_wait
        if not wait:
            return
        power = _power_w(self.hass, conf.get(CONF_EV_POWER_ENTITY))
        dt = dt_util.utcnow().timestamp() - wait["t"]
        followed = False
        if power is not None:
            if wait["mode"] == evc.ZAPPI_STOPPED:
                followed = power < evc.CHARGING_W
            else:
                followed = abs(power - wait["p0"]) >= ZAPPI_FOLLOW_W
        if followed:
            wait["entry"]["response_s"] = int(dt)
            wait["entry"]["power_after_w"] = round(power)
            self._ev_cmd_wait = None
        elif dt > ZAPPI_FOLLOW_MAX_S:
            wait["entry"]["response_s"] = "none"
            self._ev_cmd_wait = None

    async def _async_ev_charger(
        self, conf: dict[str, Any], ents: dict[str, str], now: datetime, control_settings: ControlSettings
    ) -> None:
        """Drive the charger: mode, current and start/stop as the plugged-in
        car's plan says. Paused while direct control's Automatic control
        switch is off. A value is sent when the plan's value changes (plug-in,
        a choice, a grid window starting or ending, done) - not again while
        it stays the same: what's changed on the charger itself in between
        (e.g. started by hand) is left alone (as of 2026.10.28; up to then
        it was put back every minute, so a charge started on the charger
        was stopped again). The values sent are kept in the flow (stored)."""
        target = evc.charger_target(
            self.ev.flow, int(now.timestamp()),
            float(conf.get(CONF_EV_MIN_CURRENT, DEFAULT_EV_MIN_CURRENT)),
            float(conf.get(CONF_EV_MAX_CURRENT, DEFAULT_EV_MAX_CURRENT)),
        )
        resting = False
        if target is None and self.ev.flow is None and self.ev.rest_charger:
            # unplugged: once back to rest (as of 2026.10.31)
            target = dict(evc.REST_TARGET)
            resting = True
        self._ev_target = target
        if target is None or not self.ev_auto(control_settings):
            return
        flow = self.ev.flow
        applied: dict[str, Any] = flow.setdefault("applied", {}) if flow is not None else {}
        # A new target (a grid window starting, a new choice) is checked
        # against the charger as a whole (as of 2026.11.6): up to then only
        # the values that changed were - a charge switched on in Auto mode
        # counted as applied, so when the charger went to Manual for the grid
        # window (and stood on "waiting for start") start wasn't sent again.
        # While the target stays the same, a change made on the charger itself
        # is still left alone.
        key = [target["mode"], target.get("current"), bool(target["charge"]), target.get("why")]
        if applied.get("target") != key:
            for role in ("mode", "current", "charge"):
                applied.pop(role, None)
            applied["target"] = key
        calls: list[tuple[str, str, str, str, dict[str, Any], Any]] = []
        if applied.get("mode") != target["mode"]:
            mode_state = self.hass.states.get(ents.get("mode", ""))
            if mode_state is not None and target["mode"] in (mode_state.attributes.get("options") or [target["mode"]]):
                if mode_state.state == target["mode"]:
                    applied["mode"] = target["mode"]
                else:
                    calls.append(("mode", ents["mode"], "select", "select_option", {"option": target["mode"]}, target["mode"]))
        if target.get("current") is not None and applied.get("current") != target["current"]:
            cur_state = self.hass.states.get(ents.get("current", ""))
            if cur_state is not None:
                want = float(target["current"])
                lo, hi = cur_state.attributes.get("min"), cur_state.attributes.get("max")
                if lo is not None:
                    want = max(want, float(lo))
                if hi is not None:
                    want = min(want, float(hi))
                have = _float_state(cur_state)
                if have is not None and abs(have - want) < 0.5:
                    applied["current"] = target["current"]
                else:
                    calls.append(("current", ents["current"], "number", "set_value", {"value": want}, target["current"]))
        if applied.get("charge") != bool(target["charge"]):
            charge_state = self.hass.states.get(ents.get("charge", ""))
            if charge_state is not None and charge_state.state in ("on", "off"):
                if (charge_state.state == "on") == bool(target["charge"]):
                    applied["charge"] = bool(target["charge"])
                else:
                    service = "turn_on" if target["charge"] else "turn_off"
                    calls.append(("charge", ents["charge"], "switch", service, {}, bool(target["charge"])))
        mono = time.monotonic()
        pending = False
        for role, entity_id, domain, service, data, value in calls:
            last = self._ev_writes.get(entity_id)
            if last is not None and last[0] == value and mono - last[1] < 60:
                pending = True
                continue
            try:
                await asyncio.wait_for(
                    self.hass.services.async_call(domain, service, {"entity_id": entity_id, **data}, blocking=True), 10
                )
            except Exception as err:  # noqa: BLE001 - a failed write must not fail the cycle
                message = f"EV charger: {domain}.{service} on {entity_id} failed: {type(err).__name__}: {err}"
                if message != self._ev_error:
                    _LOGGER.warning("ESS Manager (%s): %s", self.entry.title, message)
                self._ev_error = message
                pending = True
                continue
            self._ev_writes[entity_id] = (value, mono)
            applied[role] = value
            self._ev_error = None
            _LOGGER.info("ESS Manager (%s): EV charger %s.%s %s %s (%s)", self.entry.title, domain, service, entity_id, data or "", target.get("why"))
        if resting and not pending:
            # back at rest (or already was): leave the charger alone from now on
            self.ev.rest_charger = False

    # -- the setpoint by hand on the status card (as of 2026.11.53) ---------------
    def _manual_setpoint_attr(self, conf: dict[str, Any], settings: ControlSettings) -> Optional[dict[str, Any]]:
        """For the status card's slider while Automatic control is off: the
        range, step and quick picks in kW (+ = charge), the idle value as kW
        and the separate readback (if any). None without a setpoint entity."""
        if not settings.active:
            return None
        state = self.hass.states.get(settings.target or "")
        attrs = state.attributes if state is not None else {}
        def num(key: str) -> Optional[float]:
            try:
                return float(attrs[key]) if attrs.get(key) is not None else None
            except (TypeError, ValueError):
                return None
        out = control.manual_range(
            settings.unit, settings.sign, num("min"), num("max"), num("step"),
            float(conf.get(CONF_MAX_BATTERY_CHARGE_SPEED_KW, DEFAULT_MAX_BATTERY_CHARGE_SPEED_KW)),
            float(conf.get(CONF_MAX_BATTERY_DISCHARGE_SPEED_KW, DEFAULT_MAX_BATTERY_DISCHARGE_SPEED_KW)))
        out["idle_kw"] = round(settings.idle_power_w / 1000.0, 3) + 0.0
        out["readback"] = conf.get(CONF_GRID_SETPOINT_ENTITY) or None
        out["readback_sign"] = conf.get(CONF_GRID_SETPOINT_SIGN) or DEFAULT_GRID_SETPOINT_SIGN
        return out

    async def async_manual_setpoint(self, power_kw: Optional[float], idle: bool) -> None:
        """The status card's slider (service manual_setpoint): send this
        setpoint once while Automatic control is off."""
        settings = self.control_settings()
        if idle or power_kw is None:
            value, what = settings.idle_value, "idle"
        else:
            state = self.hass.states.get(settings.target or "")
            step = None
            if state is not None:
                try:
                    step = float(state.attributes.get("step")) if state.attributes.get("step") is not None else None
                except (TypeError, ValueError):
                    step = None
            value = control.manual_value(power_kw, settings.unit, settings.sign, step)
            what = f"{power_kw:+g} kW"
        try:
            await self.controller.async_manual(settings, value, "set by hand on the status card")
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        self._record_decision({"action": control.ACTION_MANUAL, "value": value, "unit": settings.unit,
                               "sending": False, "status": None, "error": None, "night_limit": False,
                               "reason": f"by hand: {what}"})
        await self.async_request_refresh()

    # -- manual charging (as of 2026.11.52, ev_manual.py) ---------------------------
    def _ev_manual_attr(self, conf: dict[str, Any], charger: dict[str, Any], ents: dict[str, str],
                        settings: ControlSettings) -> dict[str, Any]:
        """For the EV card: whether the plan drives the charger, the switch,
        where a manual charge comes from and which button the charger matches."""
        def state(role: str) -> Optional[str]:
            st = self.hass.states.get(ents.get(role, ""))
            return st.state if st is not None and st.state not in ("unknown", "unavailable") else None
        charge = state("charge")
        current = state("current")
        try:
            current_a = float(current) if current is not None else None
        except ValueError:
            current_a = None
        min_a = float(conf.get(CONF_EV_MIN_CURRENT, DEFAULT_EV_MIN_CURRENT))
        max_a = float(conf.get(CONF_EV_MAX_CURRENT, DEFAULT_EV_MAX_CURRENT))
        return {
            "auto": self.ev_auto(settings),
            "switch": getattr(self.ev_control_entity, "entity_id", None),
            # can't be switched on while Automatic control (the battery) is off
            "can_auto": not (settings.active and not self.controller.enabled),
            "source": self.ev_manual_source,
            "battery_steered": self.ev_battery_steered(settings),
            "connected": bool(charger.get("connected")),
            "active": evm.active_action(charger.get("charger") or evc.CHARGER_VICTRON, state("mode"),
                                        None if charge is None else charge == "on", current_a, min_a, max_a),
            "last": self._ev_manual_last,
        }

    @callback
    def set_ev_control(self, on: bool) -> None:
        """The EV charger control switch (or Automatic control switching off).
        Back on: the plan's values are checked against the charger afresh."""
        on = bool(on)
        if on and not self.ev_control_on:
            if self.ev.flow is not None:
                self.ev.flow["applied"] = {}
            self._zappi_rest_applied = {}
        self.ev_control_on = on
        entity = self.ev_control_entity
        if entity is not None and entity.hass is not None:
            entity.sync_from_coordinator()

    async def async_ev_manual(self, action: Optional[str], source: Optional[str]) -> None:
        """A button on the EV card while the charger is driven by hand: one
        command to the charger (slow / fast / off), and/or where a manual
        charge comes from (grid / battery)."""
        conf = {**self.entry.data, **self.entry.options}
        if source is not None:
            self.ev_manual_source = source
            await self.async_persist_state()
        if action is None:
            await self.async_request_refresh()
            return
        if not conf.get(CONF_EV_ENABLED) or conf.get(CONF_EV_CHARGER) not in (EV_CHARGER_VICTRON, EV_CHARGER_ZAPPI):
            raise ServiceValidationError("Manual charging needs a Victron EV charger or a zappi")
        if self.ev_auto():
            raise ServiceValidationError("EV charger control is on: the plan drives the charger")
        zappi = conf.get(CONF_EV_CHARGER) == EV_CHARGER_ZAPPI
        ents = (self._zappi_entities(conf.get(CONF_EV_ZAPPI_DEVICE)) if zappi
                else self._victron_entities(conf.get(CONF_EV_VICTRON_DEVICE)))
        now = self.now()
        charger = (self._zappi_inputs(conf, ents, now, []) if zappi else self._victron_inputs(conf, ents, now, []))
        if not charger.get("connected"):
            raise ServiceValidationError("No car is plugged in")
        calls: list[tuple[str, str, dict[str, Any]]] = []
        if zappi:
            mode = evm.ZAPPI_MODES[action]
            st = self.hass.states.get(ents.get("mode", ""))
            if st is None:
                raise ServiceValidationError("The zappi's charge mode can't be found")
            calls.append(("select", "select_option", {"entity_id": ents["mode"], "option": mode}))
        else:
            target = evm.victron_target(action, float(conf.get(CONF_EV_MIN_CURRENT, DEFAULT_EV_MIN_CURRENT)),
                                        float(conf.get(CONF_EV_MAX_CURRENT, DEFAULT_EV_MAX_CURRENT)))
            mode_st = self.hass.states.get(ents.get("mode", ""))
            if target["mode"] and mode_st is not None and mode_st.state != target["mode"] \
                    and target["mode"] in (mode_st.attributes.get("options") or [target["mode"]]):
                calls.append(("select", "select_option", {"entity_id": ents["mode"], "option": target["mode"]}))
            cur_st = self.hass.states.get(ents.get("current", ""))
            if target["current"] is not None and cur_st is not None:
                want = float(target["current"])
                lo, hi = cur_st.attributes.get("min"), cur_st.attributes.get("max")
                if lo is not None:
                    want = max(want, float(lo))
                if hi is not None:
                    want = min(want, float(hi))
                calls.append(("number", "set_value", {"entity_id": ents["current"], "value": want}))
            if ents.get("charge"):
                calls.append(("switch", "turn_on" if target["charge"] else "turn_off", {"entity_id": ents["charge"]}))
        before = self.hass.states.get(ents.get("mode", ""))
        for domain, service, data in calls:
            try:
                await asyncio.wait_for(self.hass.services.async_call(domain, service, data, blocking=True), 20)
            except Exception as err:  # noqa: BLE001
                message = f"EV charger: {domain}.{service} on {data['entity_id']} failed: {type(err).__name__}: {err}"
                self._ev_error = message
                _LOGGER.warning("ESS Manager (%s): %s", self.entry.title, message)
                raise HomeAssistantError(message) from err
        self._ev_error = None
        self._ev_manual_last = {"action": action, "at": dt_util.now().isoformat(timespec="seconds")}
        if zappi:
            self._zappi_sent(conf, evm.ZAPPI_MODES[action], before.state if before else None, f"manual_{action}")
        _LOGGER.info("ESS Manager (%s): EV charger by hand: %s", self.entry.title, action)
        await self.async_request_refresh()

    async def _async_ev_send(self) -> None:
        """The notifications the EV runtime queued (questions, plans)."""
        outbox, self.ev.outbox = self.ev.outbox, []
        services = (self.ev.ctx or {}).get("notify_services") or []
        for item in outbox:
            for service in services:
                try:
                    await self.hass.services.async_call("notify", service, item["payload"], blocking=False)
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning("ESS Manager (%s): notify.%s failed: %s", self.entry.title, service, err)

    async def async_ev_flush(self) -> None:
        """Send what the EV runtime queued outside a cycle (the card's plan)."""
        await self._async_ev_send()

    async def async_ev_action(self, action: Any, reply_text: Any) -> None:
        """A tap or reply on one of the EV notifications (the Companion
        app's mobile_app_notification_action event)."""
        parsed = evn.parse_action(action)
        if parsed is None or parsed[0] != self.entry.entry_id or not self.ev.ctx:
            return
        _, token, what = parsed
        changed = self.ev.answer(token, what, reply_text if isinstance(reply_text, str) else None, int(self.now().timestamp()))
        await self._async_ev_send()
        if changed:
            self.request_replan()
            await self.async_persist_state()
            await self.async_refresh()

    async def async_persist_state(self) -> None:
        """Store now (after an edit on the EV card), not only at the end of
        the next cycle."""
        if self._restored:
            await self._async_persist()

    async def _async_persist(self) -> None:
        await self.store.async_save(
            {
                "decided_at": dt_util.now().isoformat(timespec="seconds"),
                "negative_price_plan": self._negative_price_plan,
                "spike_plan": self._spike_plan,
                "low_charge_plan": self._low_charge_plan,
                "high_discharge_plan": self._high_discharge_plan,
                "full_charge_plan": self._full_charge_plan,
                "last_full_reached": self._last_full_reached.isoformat() if self._last_full_reached else None,
                "solar_mode": self._last_solar_mode,
                "reserve_refill": self._reserve_refill,
                "ev": self.ev.as_store(),
                "hp": self.hp.as_store(),
                "accuracy": self.acc.as_store(),
                "floor": self.floor.as_store(),
                "capacity_test": self.ctest.as_store(),
                "follow": self.follow.as_store(),
                "balance_log": self.balance_log.as_store(),
                "inverter_efficiency": self.inverter_efficiency.as_store(),
                "tried_powers": self._tried_powers,
                "ev_manual_source": self.ev_manual_source,
            }
        )

    # -- heat pump (as of 2026.10.16) ------------------------------------------
    def _hp_subtract_ids(self, conf: dict[str, Any]) -> list[str]:
        """The heat pump entities the usage history leaves out right now: only
        with its own metering and while the model is used."""
        heat, cool = hp_energy_entities(conf)
        return [*heat, *cool] if self.hp.subtract else []

    def _hp_key(self, conf: dict[str, Any]) -> str:
        heat, cool = hp_energy_entities(conf)
        return "|".join([hp_meter(conf) or "", ",".join(heat), ",".join(cool), conf.get(CONF_HP_OUTDOOR_ENTITY) or ""])

    def _hp_energy_ids(self, conf: dict[str, Any]) -> list[str]:
        """Statistics behind the journal's energy: the heat pump's own, or for
        'no own metering' the household usage."""
        heat, cool = hp_energy_entities(conf)
        if heat or cool:
            return [*heat, *cool]
        if conf.get(CONF_USAGE_SOURCE) == USAGE_SOURCE_CONSUMPTION_SENSOR:
            return [e for e in conf.get(CONF_USAGE_CONSUMPTION_ENTITIES, []) or [] if e]
        src = self._energy_dashboard_sources or {}
        return [*src.get("import", []), *src.get("export", []), *src.get("solar", []), *src.get("battery_charge", []), *src.get("battery_discharge", [])]

    async def _async_hp_rows(self, conf: dict[str, Any], first: date, last: date, tz) -> list[dict[str, Any]]:
        """Journal rows for first..last from the long-term statistics."""
        start = datetime.combine(first - timedelta(days=1), datetime.min.time(), tzinfo=tz)
        end = datetime.combine(last + timedelta(days=1), datetime.min.time(), tzinfo=tz) + timedelta(hours=1)
        heat, cool = hp_energy_entities(conf)
        solar_ids = list((self._energy_dashboard_sources or {}).get("solar", []))
        ev_entity = ev_energy_entity(conf)
        ids = [*self._hp_energy_ids(conf), *solar_ids, *([ev_entity] if ev_entity else [])]
        sums = await async_fetch_hourly_sums(self.hass, ids, start, end)
        indoor_id, from_stats = self._hp_indoor_source(conf)
        mean_ids = [conf.get(CONF_HP_OUTDOOR_ENTITY), conf.get(CONF_HP_WIND_ENTITY), indoor_id if from_stats else None]
        means = await async_fetch_hourly_means(self.hass, [m for m in mean_ids if m], start, end)
        if indoor_id and not from_stats:
            means[indoor_id] = self.hp.indoor_series()
        deltas = {k: heatpump.hourly_deltas(v) for k, v in sums.items()}
        parts: dict[str, dict[int, float]] = {}
        if heat or cool:
            heat_d = heatpump.add_series(*[deltas.get(e, {}) for e in heat]) if heat else {}
            cool_d = heatpump.add_series(*[deltas.get(e, {}) for e in cool]) if cool else {}
            energy = heatpump.add_series(*[x for x in (heat_d if heat else None, cool_d if cool else None) if x is not None])
            if heat and cool:
                parts = {"heat": heat_d, "cool": cool_d}
        else:
            if conf.get(CONF_USAGE_SOURCE) == USAGE_SOURCE_CONSUMPTION_SENSOR:
                energy = heatpump.add_series(*[deltas.get(e, {}) for e in self._hp_energy_ids(conf)])
            else:
                src = self._energy_dashboard_sources or {}
                energy = {}
                for epoch in range(int(start.timestamp()), int(end.timestamp()), 3600):
                    value = _week_sample(sums, src.get("import", []), src.get("export", []), src.get("solar", []),
                                         src.get("battery_charge") or None, src.get("battery_discharge") or None, epoch)
                    if value is not None:
                        energy[epoch] = max(value, 0.0)
            if ev_entity and ev_entity in deltas:
                ev_d = deltas[ev_entity]
                energy = {k: max(v - ev_d.get(k, 0.0), 0.0) for k, v in energy.items()}
        sun = heatpump.add_series(*[deltas.get(e, {}) for e in solar_ids]) if solar_ids else None
        return heatpump.build_rows(
            first, last, tz, energy, means.get(conf.get(CONF_HP_OUTDOOR_ENTITY)) or {}, parts,
            means.get(conf.get(CONF_HP_WIND_ENTITY)) if conf.get(CONF_HP_WIND_ENTITY) else None, sun,
            means.get(indoor_id) if indoor_id else None,
        )

    # -- wind from the weather entity (as of 2026.11.54) ---------------------------
    def _hp_weather_wind(self, conf: dict[str, Any]) -> Optional[tuple[Optional[float], Optional[float]]]:
        """(m/s, degrees) from the weather entity's current state, when it's
        needed (a wind speed or direction sensor isn't set) and there is one;
        None otherwise."""
        entity_id = conf.get(CONF_HP_WEATHER_ENTITY)
        if not entity_id or (conf.get(CONF_HP_WIND_ENTITY) and conf.get(CONF_HP_WIND_DIR_ENTITY)):
            return None
        st = self.hass.states.get(entity_id)
        if st is None or st.state in ("unknown", "unavailable"):
            return None
        return self._weather_wind_of(st.attributes)

    @staticmethod
    def _weather_wind_of(attrs: Any) -> Optional[tuple[Optional[float], Optional[float]]]:
        try:
            speed = float(attrs.get("wind_speed")) if attrs.get("wind_speed") is not None else None
        except (TypeError, ValueError):
            speed = None
        if speed is not None:
            speed = round(speed * WIND_FACTORS.get(attrs.get("wind_speed_unit") or "km/h", 1.0), 2)
        direction = heatpump.bearing(attrs.get("wind_bearing"))
        return None if speed is None and direction is None else (speed, direction)

    def _hp_wind_sources(self, conf: dict[str, Any]) -> dict[str, Optional[str]]:
        """Where the wind comes from (as of 2026.11.55): the speed from the wind
        sensor, else the weather entity; the direction from the direction
        sensor, else the weather entity."""
        weather = conf.get(CONF_HP_WEATHER_ENTITY) or None
        return {"speed": conf.get(CONF_HP_WIND_ENTITY) or weather, "dir": conf.get(CONF_HP_WIND_DIR_ENTITY) or weather}

    async def _async_hp_wind_backfill(self, conf: dict[str, Any], now: datetime) -> None:
        """Once per set of wind sources: their recorded states (the recorder's
        ~10 days) as hourly wind - so the series doesn't start empty. The speed
        from the wind sensor's own history (as of 2026.11.55; it may have no
        statistics yet) or the weather entity's, the direction likewise. Nothing
        read (an entity left out of the recorder): tried again a day later."""
        src = self._hp_wind_sources(conf)
        if not src["speed"] and not src["dir"]:
            return
        key = f"speed:{src['speed'] or '-'}|dir:{src['dir'] or '-'}"
        if self.hp.wind_src == key or now.timestamp() < self._hp_wind_tried_at:
            return
        start = now - timedelta(days=11)
        end_h = now.timestamp() // 3600 * 3600
        read: dict[str, int] = {}
        states_by: dict[str, list] = {}
        for entity_id in {e for e in src.values() if e}:
            try:
                states_by[entity_id] = await async_fetch_state_changes(self.hass, entity_id, start, now)
            except Exception as err:  # noqa: BLE001 - a recorder that can't be read: live only
                _LOGGER.debug("ESS Manager (%s): history of %s not read for the wind: %s", self.entry.title, entity_id, err)
                states_by[entity_id] = []
            read[entity_id] = len(states_by[entity_id])

        def samples(entity_id: Optional[str], part: str) -> list[tuple[float, Optional[float], Optional[float]]]:
            out = []
            for st in states_by.get(entity_id or "", []):
                if st.state in ("unknown", "unavailable"):
                    continue
                if entity_id.startswith("weather."):
                    ww = self._weather_wind_of(st.attributes)
                    if ww is None:
                        continue
                    value = ww[0] if part == "speed" else ww[1]
                elif part == "speed":
                    try:
                        value = float(st.state) * WIND_FACTORS.get(st.attributes.get("unit_of_measurement") or "m/s", 1.0)
                    except (TypeError, ValueError):
                        continue
                else:
                    value = heatpump.bearing(st.state)
                if value is not None:
                    out.append((st.last_updated.timestamp(), value if part == "speed" else None,
                                value if part == "dir" else None))
            return sorted(out, key=lambda x: x[0])

        speed_h = heatpump.wind_hours(samples(src["speed"], "speed"), start.timestamp(), end_h)
        dir_h = heatpump.wind_hours(samples(src["dir"], "dir"), start.timestamp(), end_h)
        hours = {h: [(speed_h.get(h) or [None, None])[0], (dir_h.get(h) or [None, None])[1]]
                 for h in set(speed_h) | set(dir_h)}
        self.hp.wind_read = {"at": now.isoformat(timespec="seconds"), "states": read,
                             "hours_speed": len(speed_h), "hours_dir": len(dir_h)}
        if hours:
            self.hp.add_wind_hours(hours, now.timestamp(), src=key)
            self.hp.fill_wind_days(dt_util.get_default_time_zone(), renew=True)
        else:
            self._hp_wind_tried_at = now.timestamp() + 86400        # nothing in the recorder: again tomorrow
        _LOGGER.info("ESS Manager (%s): wind history read - speed %d hours (%s), direction %d hours (%s)", self.entry.title,
                     len(speed_h), src["speed"], len(dir_h), src["dir"])

    def _hp_wind_hourly(self, conf: dict[str, Any], means: dict[str, dict[int, float]]) -> Optional[dict[int, float]]:
        """The wind per hour for the house's fits: the wind sensor's statistics,
        or (as of 2026.11.54) the series recorded from the weather entity."""
        own = self.hp.wind_series() if (conf.get(CONF_HP_WIND_ENTITY) or conf.get(CONF_HP_WEATHER_ENTITY)) else {}
        if conf.get(CONF_HP_WIND_ENTITY):
            # (as of 2026.11.55) the statistics win; hours they lack (a sensor that
            # got them only lately) come from the series recorded here
            return {**own, **(means.get(conf[CONF_HP_WIND_ENTITY]) or {})} or None
        return own or None

    async def _async_hp_weather(self, conf: dict[str, Any], now: datetime, tz) -> dict[str, Any]:
        """The weather entity's forecast per day, read every 30 minutes."""
        entity_id = conf.get(CONF_HP_WEATHER_ENTITY)
        if not entity_id:
            return {}
        if self._hp_weather_at is not None and now - self._hp_weather_at < timedelta(minutes=30):
            return self._hp_weather
        self._hp_weather_at = now
        lists: dict[str, list] = {}
        for kind in ("hourly", "daily"):
            try:
                resp = await self.hass.services.async_call(
                    "weather", "get_forecasts", {"entity_id": entity_id, "type": kind}, blocking=True, return_response=True
                )
                lists[kind] = list(((resp or {}).get(entity_id) or {}).get("forecast") or [])
            except Exception as err:  # noqa: BLE001 - a weather entity without this forecast type
                _LOGGER.debug("ESS Manager: no %s forecast from %s: %s", kind, entity_id, err)
                lists[kind] = []
        state = self.hass.states.get(entity_id)
        unit = (state.attributes.get("wind_speed_unit") if state else None) or "km/h"
        self._hp_wind_factor = WIND_FACTORS.get(unit, 1.0)
        self._hp_hourly = lists["hourly"]
        self._hp_weather = heatpump.weather_days(lists["hourly"], lists["daily"], tz, self._hp_wind_factor)
        # (as of 2026.11.56) a wind sensor with a forecast of its own: its wind
        # speed for the forecast too - learnt and forecast from the same source
        self.hp.wind_forecast_src = entity_id
        wind_id = conf.get(CONF_HP_WIND_ENTITY)
        wst = self.hass.states.get(wind_id) if wind_id else None
        if wst is not None:
            wind = heatpump.sensor_wind_forecast(
                wst.attributes.get("forecast"), WIND_FACTORS.get(wst.attributes.get("unit_of_measurement") or "m/s", 1.0), tz)
            if wind:
                self._hp_weather, self._hp_hourly = heatpump.apply_wind_forecast(
                    self._hp_weather, self._hp_hourly, wind, tz, self._hp_wind_factor)
                self.hp.wind_forecast_src = wind_id
        return self._hp_weather

    def _hp_indoor_source(self, conf: dict[str, Any]) -> tuple[Optional[str], bool]:
        """(entity, from statistics): the indoor temperature sensor when set,
        else a thermostat's current temperature (as of 2026.10.17 - no
        statistics: the recorder's last ~10 days, then recorded live)."""
        if conf.get(CONF_HP_INDOOR_ENTITY):
            return conf[CONF_HP_INDOOR_ENTITY], True
        sp = conf.get(CONF_HP_SETPOINT_ENTITY) or ""
        if sp.startswith("climate."):
            return sp, False
        return None, False

    def _climate_temp(self, value: Any) -> Optional[float]:
        try:
            v = float(value)
        except (TypeError, ValueError):
            return None
        if self.hass.config.units.temperature_unit == "\u00b0F":
            v = (v - 32) / 1.8
        return v

    def _hp_demand_source(self, conf: dict[str, Any]) -> tuple[Optional[str], Optional[str]]:
        """Where the heat demand comes from: the heat pump's heat demand
        switch of the floor control when that's set up (as of 2026.10.38 -
        the heat pump heats only while it's on; hot water and cooling run
        outside it), else the thermostat (a climate entity as the wanted
        temperature). (entity, "switch" / "climate") or (None, None)."""
        if conf.get(CONF_HP_ENABLED) and conf.get(CONF_FLOOR_ENABLED) and conf.get(CONF_FLOOR_DEMAND_ENTITY):
            return conf[CONF_FLOOR_DEMAND_ENTITY], "switch"
        sp = conf.get(CONF_HP_SETPOINT_ENTITY) or ""
        if sp.startswith("climate."):
            return sp, "climate"
        return None, None

    def _hp_demand_now(self, conf: dict[str, Any]) -> Optional[bool]:
        entity_id, kind = self._hp_demand_source(conf)
        st = self.hass.states.get(entity_id) if entity_id else None
        if st is None:
            return None
        if kind == "switch":
            return heatpump.switch_demand(st.state)
        return heatpump.climate_demand(st.state, dict(st.attributes))

    async def _async_hp_demand(self, conf: dict[str, Any], now: datetime, tz) -> None:
        """The heat demand per day of the last days (the recorder keeps
        about 10) into the journal: a cool day without demand isn't fitted
        (2026.10.17) - from the heat demand switch or the thermostat (see
        _hp_demand_source); from then on it's also recorded live. The
        thermostat's wanted and current temperature come along when the
        wanted temperature is a climate entity."""
        demand_id, kind = self._hp_demand_source(conf)
        start = now - timedelta(days=11)
        midnight = dt_util.start_of_local_day(now)
        if kind == "switch":
            sw_states = await async_fetch_state_changes(self.hass, demand_id, start, now)
            sw_changes = [(int(st.last_updated.timestamp()), heatpump.switch_demand(st.state)) for st in sw_states]
            hours = heatpump.demand_hours(sw_changes, int(start.timestamp()), int(midnight.timestamp()), tz)
            if hours:
                self.hp.set_demand(hours, now.astimezone(tz).date())
        entity_id = conf.get(CONF_HP_SETPOINT_ENTITY) or ""
        if not entity_id.startswith("climate."):
            return
        states = await async_fetch_state_changes(self.hass, entity_id, start, now)
        if kind == "climate":
            changes = [(int(st.last_updated.timestamp()), heatpump.climate_demand(st.state, dict(st.attributes))) for st in states]
            hours = heatpump.demand_hours(changes, int(start.timestamp()), int(midnight.timestamp()), tz)
            if hours:
                self.hp.set_demand(hours, now.astimezone(tz).date())
        # its current temperature too, per hour (the indoor temperature
        # without a separate sensor)
        # and its wanted temperature per day
        wanted = [(int(st.last_updated.timestamp()), self._climate_temp(st.attributes.get("temperature"))) for st in states]
        sp_days = heatpump.daily_means(
            heatpump.step_hourly_means(wanted, int(start.timestamp()), int(midnight.timestamp())), tz
        )
        if sp_days:
            self.hp.set_setpoints(sp_days, now.astimezone(tz).date())
        # (as of 2026.11.20) its switches, wanted temperature and demand per hour: the thermostat learned
        try:
            now_hour = int(now.timestamp()) // 3600 * 3600
            first = int(start.timestamp()) // 3600 * 3600 + 3600  # the first hour may be partly before the read
            rows = [(int(st.last_updated.timestamp()), st.state, thermostat.demand(st.state, dict(st.attributes)),
                     self._climate_temp(st.attributes.get("current_temperature")),
                     self._climate_temp(st.attributes.get("temperature"))) for st in states]
            sp_hours = {h: v for h, v in heatpump.step_hourly_means(wanted, first, now_hour).items() if h >= first}
            on_hours = {h: v for h, v in thermostat.on_seconds([(r[0], r[2]) for r in rows], first, now_hour).items() if h >= first}
            events = thermostat.switch_events(rows)
            self.hp.add_thermostat(events, sp_hours, on_hours, now.timestamp())
            self._thermo_read = {
                "at": now.isoformat(timespec="seconds"), "entity": entity_id, "rows": len(rows),
                "with_action": sum(1 for r in rows if r[2] is not None),
                "switches": len(events), "clean": sum(1 for e in events if e[5]),
                "kept": len(self.hp.thermo.get("events") or []), "error": None,
            }
        except Exception as err:  # noqa: BLE001 - the house model goes on without it
            _LOGGER.warning("ESS Manager (%s): thermostat switches not read: %s: %s", self.entry.title, type(err).__name__, err)
            self._thermo_read = {"at": now.isoformat(timespec="seconds"), "entity": entity_id,
                                 "rows": len(states), "error": f"{type(err).__name__}: {err}"}
        temps = [(int(st.last_updated.timestamp()), self._climate_temp(st.attributes.get("current_temperature"))) for st in states]
        self.hp.add_indoor_hours(
            heatpump.step_hourly_means(temps, int(start.timestamp()), int(now.timestamp()) // 3600 * 3600), now.timestamp()
        )

    async def _async_hp_inputs(self, conf: dict[str, Any], today: date, tz) -> Optional[dict[str, Any]]:
        """The hourly series the house is learned from (as of 2026.11.67 apart
        from the fits, for the diagnostics too): the last THERMAL_DAYS up to
        `today`'s midnight from the recorder's statistics (the indoor
        temperature from what was recorded of the thermostat's when it has
        none). None without an indoor temperature or the heat pump's own
        metering. Reads only - nothing is learned or kept here."""
        indoor_id, from_stats = self._hp_indoor_source(conf)
        heat, cool = hp_energy_entities(conf)
        if not indoor_id or not (heat or cool):
            return None
        start = datetime.combine(today - timedelta(days=heatpump.THERMAL_DAYS), datetime.min.time(), tzinfo=tz)
        end = datetime.combine(today, datetime.min.time(), tzinfo=tz)
        solar_ids = list((self._energy_dashboard_sources or {}).get("solar", []))
        # (as of 2026.11.10) the heat meter and all of the heat pump's electricity
        th_id = conf.get(CONF_HP_THERMAL_ENTITY) if hp_meter(conf) == HP_METER_SEPARATE else None
        el_tot_id = conf.get(CONF_HP_ELECTRIC_TOTAL_ENTITY) if th_id else None
        # (as of 2026.11.11) the household's electricity: its own heat indoors
        src = self._energy_dashboard_sources
        if src is None:
            try:
                src = energy_prefs_to_sources(await async_get_energy_prefs(self.hass))
            except Exception as err:  # noqa: BLE001 - no Energy dashboard: no own heat
                _LOGGER.debug("ESS Manager: no Energy dashboard for the house's own heat: %s", err)
                src = {}
        src = src or {}
        house_ids = [*src.get("import", []), *src.get("export", []), *src.get("battery_charge", []), *src.get("battery_discharge", [])]
        ev_id = ev_energy_entity(conf)
        sums = await async_fetch_hourly_sums(
            self.hass, [i for i in [*heat, *cool, *solar_ids, th_id, el_tot_id, *house_ids, ev_id] if i], start, end)
        cop_id = conf.get(CONF_HP_COP_ENTITY)
        mean_ids = [indoor_id if from_stats else None, conf.get(CONF_HP_OUTDOOR_ENTITY), conf.get(CONF_HP_WIND_ENTITY), cop_id]
        means = await async_fetch_hourly_means(self.hass, [m for m in mean_ids if m], start, end)
        if not from_stats:
            means[indoor_id] = {h: v for h, v in self.hp.indoor_series().items() if start.timestamp() <= h < end.timestamp()}
        deltas = {k: heatpump.hourly_deltas(v) for k, v in sums.items()}
        return {
            "indoor_id": indoor_id, "from_stats": from_stats, "heat": heat, "cool": cool, "start": start, "end": end,
            "solar_ids": solar_ids, "th_id": th_id, "el_tot_id": el_tot_id, "src": src, "ev_id": ev_id, "sums": sums,
            "cop_id": cop_id, "outdoor_id": conf.get(CONF_HP_OUTDOOR_ENTITY), "means": means, "deltas": deltas,
            "energy": heatpump.add_series(*[deltas.get(e, {}) for e in [*heat, *cool]]),
            "sun": heatpump.add_series(*[deltas.get(e, {}) for e in solar_ids]) if solar_ids else None,
            "wind": self._hp_wind_hourly(conf, means),
        }

    async def _async_hp_hourly_inputs(self, inp: dict[str, Any]) -> dict[str, Any]:
        """The hourly model's own series on top of _async_hp_inputs: heating
        and cooling apart, the COP sensor's hourly minimum, the heat into the
        house and the household's own electricity."""
        deltas, heat, cool = inp["deltas"], inp["heat"], inp["cool"]
        cop_id, th_id, el_tot_id, src, sums = inp["cop_id"], inp["th_id"], inp["el_tot_id"], inp["src"], inp["sums"]
        heat_only = heatpump.add_series(*[deltas.get(e, {}) for e in heat]) if heat else {}
        # the COP sensor's hourly minimum: only hours it ran throughout count (2026.10.38)
        cop_min = None
        if cop_id:
            try:
                cop_min = (await async_fetch_hourly_means(self.hass, [cop_id], inp["start"], inp["end"], field="min")).get(cop_id) or {}
            except Exception as err:  # noqa: BLE001 - no minimum: the COP fit as before
                _LOGGER.debug("ESS Manager: COP minimum not read: %s", err)
        cool_only = heatpump.add_series(*[deltas.get(e, {}) for e in cool]) if cool else None
        # the heat that went into the house per hour (as of 2026.11.10): the
        # heat meter's heat by the heating's share of the electricity
        heat_th = None
        if th_id and deltas.get(th_id):
            heat_th = heatpump_house.heating_heat(deltas[th_id], heat_only, deltas.get(el_tot_id) if el_tot_id else None)
        gains = None
        if src.get("import"):
            gains = {}
            hp_el = heatpump.add_series(*[deltas.get(e, {}) for e in [*heat, *cool]])
            ev_id = inp["ev_id"]
            ev_el = deltas.get(ev_id, {}) if ev_id else {}
            for h in hp_el:
                used = _week_sample(sums, src.get("import", []), src.get("export", []), inp["solar_ids"],
                                    src.get("battery_charge", []), src.get("battery_discharge", []), h)
                if used is not None:
                    gains[h] = round(max(used - hp_el.get(h, 0.0) - (ev_el.get(h) or 0.0), 0.0), 3)
            if not gains:
                gains = None
        return {"heat_only": heat_only, "cop_min": cop_min, "cool_only": cool_only, "heat_th": heat_th, "gains": gains}

    def _hp_house_view(self, inp: dict[str, Any], hourly: Optional[dict[str, Any]], today: date) -> dict[str, Any]:
        """What the house is learned from, as read (2026.11.67, for the
        diagnostics): the series by name, with the thermostat's and floor
        control's hours from the store."""
        means, cop_id = inp["means"], inp["cop_id"]
        series: dict[str, Any] = {
            "indoor": means.get(inp["indoor_id"]) or {}, "outdoor": means.get(inp["outdoor_id"]) or {},
            "hp_el": inp["energy"], "sun": inp["sun"], "wind": inp["wind"], "cop": means.get(cop_id) if cop_id else None,
        }
        if hourly is not None:
            series.update({
                "heat_el": hourly["heat_only"], "cool_el": hourly["cool_only"], "heat_th": hourly["heat_th"],
                "gains": hourly["gains"], "cop_min": hourly["cop_min"],
                "wanted": self.hp.thermostat_series("sp") or None, "thermostat_on_s": self.hp.thermostat_series("on") or None,
                "ess_s": self.hp.thermostat_series("ess") or None,
                "ess_min_kw": self.hp.thermostat_series("ess_min") or None,
            })
        return {"start": int(inp["start"].timestamp()), "end": int(inp["end"].timestamp()), "day": today.isoformat(),
                "indoor_id": inp["indoor_id"], "indoor_from_stats": inp["from_stats"], "series": series}

    async def async_house_data(self) -> Optional[dict[str, Any]]:
        """The house's data for the diagnostics (2026.11.67): as the last fit
        read it, or - none since the start (the fit runs once a day and the
        day's fit comes from the store) - read now, without learning."""
        if self._hp_house_data:
            return self._hp_house_data
        conf = {**self.entry.data, **self.entry.options}
        if not conf.get(CONF_HP_ENABLED):
            return None
        now = dt_util.now()
        inp = await self._async_hp_inputs(conf, now.date(), now.tzinfo)
        if inp is None:
            return None
        hourly = await self._async_hp_hourly_inputs(inp) if conf.get(CONF_HP_HOURLY_ENABLED) else None
        return self._hp_house_view(inp, hourly, now.date())

    async def _async_floor_rc_fit(self, conf: dict[str, Any], inp: dict[str, Any], hourly: dict[str, Any],
                                  today: date) -> None:
        """Floor control's model of the floor and the room (house_rc.fit, as of
        2026.11.70) from the house's hours - with the daily house fit, and on its
        own when it's missing or from another day (after a restart the day's
        house fit comes from the store). Needs the heat into the house (a heat
        meter); without floor control nothing."""
        if not self.floor_configured(conf):
            self.floor.rc = {}
            return
        heat_th = hourly.get("heat_th")
        if not heat_th:
            self.floor.rc = {"ok": False, "reason": "no_heat_meter", "day": today.isoformat()}
            return
        means = inp["means"]
        try:
            rc_fit = await self.hass.async_add_executor_job(
                house_rc.fit, means.get(inp["indoor_id"]) or {}, means.get(inp["outdoor_id"]) or {}, heat_th, inp["sun"],
                hourly.get("cool_only"), int(inp["end"].timestamp()), house_rc.params_of(self.floor.rc),
            )
        except Exception as err:  # noqa: BLE001 - floor control waits for the model
            _LOGGER.warning("ESS Manager (%s): floor and room model not fitted: %s: %s",
                            self.entry.title, type(err).__name__, err)
            return
        self.floor.rc = {**rc_fit, "day": today.isoformat()}
        _LOGGER.info("ESS Manager (%s): floor and room model %s - %s stretches, check %s",
                     self.entry.title, "fits" if rc_fit.get("ok") else f"not used ({rc_fit.get('reason')})",
                     rc_fit.get("n"), rc_fit.get("check"))

    async def _async_hp_thermal(self, conf: dict[str, Any], today: date, tz) -> None:
        """The house's cooling rate (heatpump.fit_thermal) from the last
        THERMAL_DAYS of the indoor temperature (its statistics, or what was
        recorded of the thermostat's), once a day. Needs the heat pump's own
        metering (the hours it didn't heat)."""
        inp = await self._async_hp_inputs(conf, today, tz)
        if inp is None:
            self.hp.thermal = None
            self.hp.indoor_days = {}
            return
        indoor_id, means, energy, end = inp["indoor_id"], inp["means"], inp["energy"], inp["end"]
        cop_id, outdoor_id = inp["cop_id"], inp["outdoor_id"]
        # (as of 2026.11.43) yesterday's last hour: the recorder writes an hour's
        # statistics a few seconds after the hour, the first cycle after midnight
        # can come before that - then all of yesterday fell out of the house
        # model's self-check (a day counts only when complete) until the next
        # night. Wait for it, retried every few minutes; past LAST_HOUR_WAIT_S
        # after midnight (a sensor that stopped) fitted without it, as before.
        last_h = int(end.timestamp()) - 3600
        if (last_h not in energy or (outdoor_id and last_h not in (means.get(outdoor_id) or {}))) \
                and dt_util.utcnow().timestamp() - end.timestamp() < LAST_HOUR_WAIT_S:
            self._hp_thermal_tried_at = dt_util.utcnow().timestamp() - 3600 + LAST_HOUR_RETRY_S
            _LOGGER.debug("ESS Manager (%s): yesterday's last hour not in the statistics yet - house model waits",
                          self.entry.title)
            return
        sun, wind = inp["sun"], inp["wind"]
        # (2026.11.67) what the house is learned from, as read - for the diagnostics
        self._hp_house_data = self._hp_house_view(inp, None, today)
        # the usual indoor temperature per hour comes from these days
        self.hp.indoor_days = heatpump.indoor_hours(means.get(indoor_id) or {}, tz)
        self.hp.thermal = heatpump.fit_thermal(
            means.get(indoor_id) or {}, means.get(conf.get(CONF_HP_OUTDOOR_ENTITY)) or {}, energy, wind, sun
        )
        self.hp.thermal_day = today.isoformat()
        if self.hp.thermal:
            self.hp.thermal["src"] = indoor_id
            _LOGGER.info(
                "ESS Manager (%s): house cooling learned from %d hours: %.3f per hour (time constant %.0f h, floor heat %d h)",
                self.entry.title, self.hp.thermal["n"], self.hp.thermal["k"], 1 / self.hp.thermal["k"], self.hp.thermal["off_hours"],
            )
        # the house hour by hour (2026.10.17, step 1): COP, fit, self-check
        if not conf.get(CONF_HP_HOURLY_ENABLED):
            self.hp.house = None
            return
        hourly = await self._async_hp_hourly_inputs(inp)
        heat_only, cop_min, cool_only = hourly["heat_only"], hourly["cop_min"], hourly["cool_only"]
        heat_th, gains = hourly["heat_th"], hourly["gains"]
        # (as of 2026.11.70) floor control's own model: the floor and the room, from the same hours
        await self._async_floor_rc_fit(conf, inp, hourly, today)
        model = self.hp.model
        profile = (heatpump.indoor_profile(self.hp.indoor_days, heatpump.heating_dates(model, self.hp.journal))
                   if model and self.hp.indoor_days else None)
        # the thermostat learned from its switches (as of 2026.11.20) - a climate entity as the wanted temperature
        thermo = on_s = sp_hours = ess_s = None
        if (conf.get(CONF_HP_SETPOINT_ENTITY) or "").startswith("climate."):
            thermo = thermostat.learn(self.hp.thermo.get("events") or [], dt_util.utcnow().timestamp())
            on_s = self.hp.thermostat_series("on") or None
            sp_hours = self.hp.thermostat_series("sp") or None
            # (as of 2026.11.35) the hours ESS Manager switched the heat demand itself
            ess_s = self.hp.thermostat_series("ess") or None
            if ess_s:
                await self._async_hp_ess_min_backfill(sp_hours or {}, means.get(conf.get(CONF_HP_OUTDOOR_ENTITY)) or {}, tz)
        self._hp_house_data = self._hp_house_view(inp, hourly, today)
        learned = await self.hass.async_add_executor_job(
            heatpump_house.learn,
            means.get(indoor_id) or {}, means.get(conf.get(CONF_HP_OUTDOOR_ENTITY)) or {}, heat_only, wind, sun,
            cool_only, means.get(cop_id) if cop_id else None, tz, today, profile, heatpump.hourly_shape(self.hp.journal, today),
            cop_min, heat_th, gains, thermo, on_s, sp_hours, ess_s,
            self.hp.thermostat_series("ess_min") or None,
        )
        self.hp.house = {**learned, "day": today.isoformat(), "key": self._hp_house_key(conf),
                         # the usual own electricity per local hour, for the forecast (as of 2026.11.11)
                         "gains_profile": heatpump_house.gains_profile(gains, tz, today) if gains else None}
        rev = learned.get("review") or {}
        _LOGGER.info(
            "ESS Manager (%s): house model %s - self-check over %s days: error per %s h block %s kWh (pattern %s), indoor %s degC%s",
            self.entry.title, "fitted" if learned.get("model") else "not fitted yet", rev.get("days"),
            rev.get("block_hours"), rev.get("hour_error_kwh"), rev.get("pattern_error_kwh"), rev.get("temp_error_c"),
            " - used for the planning" if rev.get("passed") else "",
        )

    async def _async_hp_ess_min_backfill(self, sp_hours: dict[int, float], outdoor: dict[int, float], tz) -> None:
        """Once (as of 2026.11.63): the minimum floor temperature's heat for the
        hours ESS Manager switched before it was kept per hour - from the
        recorder's history of the minimum floor temperature number, the
        floor's emission now and the wanted temperature of that hour; only on
        days below the heating limit (2026.11.62). Hours it can't tell get 0
        (as the self-check played them up to then)."""
        hours = self.hp.ess_hours_without_min()
        if not hours or self.hp.thermo.get("ess_min_read"):
            return
        found: dict[int, float] = {h: 0.0 for h in hours}
        entity_id = getattr(self._numbers.get(NUM_FLOOR_MIN_TEMP), "entity_id", None)
        k = (self.hp.floor_min or {}).get("k") or ((self.floor.model or {}).get("u") if (self.floor.model or {}).get("ok") else None)
        tb = (self.hp.model or {}).get("tb")
        if entity_id and k:
            try:
                states = await async_fetch_numeric_states(
                    self.hass, entity_id, dt_util.utc_from_timestamp(hours[0]), dt_util.utcnow())
            except Exception as err:  # noqa: BLE001 - no history: the hours stay without a minimum
                _LOGGER.debug("ESS Manager: minimum floor temperature history not read: %s", err)
                states = []
            day_mean: dict[str, Optional[float]] = {}
            for h in hours:
                t_min = None
                for ts, v in states:
                    if ts <= h + 1800:
                        t_min = v
                    else:
                        break
                wanted = sp_hours.get(h)
                if not t_min or t_min <= fc.MIN_FLOOR_OFF or wanted is None:
                    continue
                d = datetime.fromtimestamp(h, tz).date().isoformat()
                if d not in day_mean:
                    vals = [v for hh_, v in outdoor.items() if datetime.fromtimestamp(hh_, tz).date().isoformat() == d]
                    day_mean[d] = sum(vals) / len(vals) if vals else None
                if tb is not None and day_mean[d] is not None and day_mean[d] >= tb:
                    continue
                q = fc.min_floor_heat({"u": k}, t_min, [wanted])
                found[h] = q[0] if q else 0.0
        self.hp.set_ess_min(found)
        _LOGGER.info("ESS Manager (%s): minimum floor temperature of %d earlier floor control hours read back (%d with heat)",
                     self.entry.title, len(found), sum(1 for v in found.values() if v))

    def _hp_house_key(self, conf: dict[str, Any]) -> str:
        """What the house model is learned from (as of 2026.11.11)."""
        return "|".join([
            heatpump_house.MODEL_VERSION, self._hp_indoor_source(conf)[0] or "",
            conf.get(CONF_HP_THERMAL_ENTITY) or "", conf.get(CONF_HP_ELECTRIC_TOTAL_ENTITY) or "",
            conf.get(CONF_HP_COP_ENTITY) or "",
        ])

    def _hp_setpoint(self, conf: dict[str, Any]) -> Optional[float]:
        entity_id = conf.get(CONF_HP_SETPOINT_ENTITY)
        if not entity_id:
            return None
        if entity_id.startswith("climate."):
            state = self.hass.states.get(entity_id)
            value = state.attributes.get("temperature") if state else None
            try:
                return float(value) if value is not None else None
            except (TypeError, ValueError):
                return None
        return _get_float_state(self.hass, entity_id, default=None)

    def _hp_controls(self) -> Optional[dict[str, Any]]:
        """The card's steering controls (entity ids) while both steps are on."""
        if not self.plan_enabled(HP_STEERING_PLAN):
            return None
        ids = {}
        for name, key in (("day", NUM_HP_DAY_TEMP), ("night", NUM_HP_NIGHT_TEMP), ("delta", NUM_HP_BUFFER_DELTA),
                          ("day_from", NUM_HP_DAY_FROM), ("night_from", NUM_HP_NIGHT_FROM)):
            entity = self._numbers.get(key)
            ids[name] = getattr(entity, "entity_id", None)
        ids["switch"] = getattr(self.hp_steering_entity, "entity_id", None)
        ids["on"] = self.hp_steering_on
        return ids

    def hp_schedule(self, hour0: int, hours: int, tz, override: bool = True) -> list[float]:
        """The day/night temperature per hour from the card's settings - (as of
        2026.12.10) with a temporary temperature in the hours before its end time."""
        base = heatpump_house.day_night(
            self.get_number(NUM_HP_DAY_TEMP, 20.5), self.get_number(NUM_HP_NIGHT_TEMP, 19.0),
            int(self.get_number(NUM_HP_DAY_FROM, 7)), int(self.get_number(NUM_HP_NIGHT_FROM, 22)), hour0, hours, tz,
        )
        return ho.apply(base, hour0, self.hp.override) if override else base

    def _hp_override_end(self, why: str) -> None:
        ov = self.hp.override
        if not ov:
            return
        self.hp.override_last = {**ov, "ended": dt_util.utcnow().timestamp(), "why": why}
        self.hp.override = {}
        _LOGGER.info("ESS Manager (%s): heat pump - temporary temperature %.1f ended (%s)", self.entry.title,
                     float(ov.get("t") or 0.0), why)

    async def async_hp_override(self, temperature: float, until: Optional[datetime]) -> None:
        """Action heat_pump_override (as of 2026.12.10): both temperatures to
        `temperature` at once - the thermostat too - until released or, with an
        end time, until the warm-up has to start (heat_override.py)."""
        conf = {**self.entry.data, **self.entry.options}
        if not self.hp_steering_active(conf):
            raise ServiceValidationError("Heat pump steering is off: a temporary temperature needs it on")
        now_ts = dt_util.utcnow().timestamp()
        until_ts = None
        if until is not None:
            if until.tzinfo is None:
                until = until.replace(tzinfo=dt_util.get_default_time_zone())
            until_ts = until.timestamp()
            if until_ts <= now_ts:
                raise ServiceValidationError("The end time lies in the past")
        self.hp.override = {"t": round(float(temperature), 2), "until": until_ts, "set_at": now_ts,
                            "warm_from": None, "warm_hours": None, "power_kw": None, "power_source": None}
        self.hp._plan_cache = None
        _LOGGER.info("ESS Manager (%s): heat pump - temporary temperature %.1f%s", self.entry.title, float(temperature),
                     f" until {dt_util.as_local(until).isoformat()}" if until is not None else "")
        await self._async_hp_climate_now(conf, float(temperature))
        await self.async_persist_state()
        await self.async_request_refresh()

    async def async_hp_override_end(self) -> None:
        """Action heat_pump_override_end: the normal day/night temperatures at once."""
        conf = {**self.entry.data, **self.entry.options}
        if not self.hp.override:
            return
        self._hp_override_end("by hand")
        self.hp._plan_cache = None
        if self.hp_steering_active(conf):
            tz = dt_util.get_default_time_zone()
            hour0 = int(dt_util.now().replace(minute=0, second=0, microsecond=0).timestamp())
            await self._async_hp_climate_now(conf, self.hp_schedule(hour0, 1, tz)[0])
        await self.async_persist_state()
        await self.async_request_refresh()

    async def _async_hp_climate_now(self, conf: dict[str, Any], temperature: float) -> None:
        """The thermostat to `temperature` now (on its step), as steering would."""
        entity_id = conf.get(CONF_HP_SETPOINT_ENTITY) or ""
        state = self.hass.states.get(entity_id)
        if state is None:
            return
        try:
            step = float(state.attributes.get("target_temp_step") or 0.5)
        except (TypeError, ValueError):
            step = 0.5
        value = round(round(temperature / step) * step, 2)
        await self._async_set_climate(entity_id, value)
        self.hp.steer["last_set"] = value
        self.hp.steer.pop("override_until", None)

    def hp_steering_active(self, conf: dict[str, Any]) -> bool:
        return (
            self.plan_enabled(HP_STEERING_PLAN) and self.hp_steering_on
            and (conf.get(CONF_HP_SETPOINT_ENTITY) or "").startswith("climate.")
        )

    async def _async_hp_steer(self, conf: dict[str, Any], now: datetime, tz, attribute: dict[str, Any]) -> None:
        """Step 2, steering (as of 2026.10.17; on in Configure and on the
        card): the thermostat follows the day/night temperatures - plus the
        buffer plan (warmer in cheap/sunny hours, cooler in expensive ones,
        within the range) once the hour-by-hour model passed its self-check.
        A change by hand wins until the next day/night switch. Switched off:
        back to the plain day/night temperature once, then left alone."""
        entity_id = conf.get(CONF_HP_SETPOINT_ENTITY) or ""
        if not entity_id.startswith("climate."):
            return
        steer = self.hp.steer
        state = self.hass.states.get(entity_id)
        try:
            current = float(state.attributes.get("temperature")) if state else None
        except (TypeError, ValueError):
            current = None
        hour0 = int(now.replace(minute=0, second=0, microsecond=0).timestamp())
        schedule = self.hp_schedule(hour0, 48, tz)
        if not self.hp_steering_active(conf):
            if steer.get("last_set") is not None and current is not None and abs(current - steer["last_set"]) <= 0.05 \
                    and abs(current - schedule[0]) > 0.05:
                await self._async_set_climate(entity_id, schedule[0])
                _LOGGER.info("ESS Manager (%s): steering off - thermostat back to %.1f", self.entry.title, schedule[0])
            self.hp.steer = {}
            return
        if state is None or state.state in ("off", "unavailable", "unknown") or current is None:
            return
        if steer.get("override_until"):
            if now.timestamp() < steer["override_until"]:
                return
            steer.pop("override_until", None)
            steer.pop("last_set", None)
        last = steer.get("last_set")
        if last is not None and abs(current - last) > 0.05:
            switch = next((hour0 + i * 3600 for i in range(1, len(schedule)) if schedule[i] != schedule[i - 1]), hour0 + 12 * 3600)
            steer["override_until"] = switch
            steer.pop("last_set", None)
            _LOGGER.info("ESS Manager (%s): thermostat changed by hand - steering waits until the next day/night switch", self.entry.title)
            return
        house = attribute.get("house_model") or {}
        desired = house.get("setpoint_now")
        if desired is None:
            desired = schedule[0]
        step = state.attributes.get("target_temp_step") or 0.5
        try:
            step = float(step)
        except (TypeError, ValueError):
            step = 0.5
        desired = round(round(desired / step) * step, 2)
        if abs(current - desired) > 0.05:
            await self._async_set_climate(entity_id, desired)
            _LOGGER.info("ESS Manager (%s): steering - thermostat %.1f -> %.1f", self.entry.title, current, desired)
        steer["last_set"] = desired

    # -- floor control (as of 2026.10.23) -------------------------------------------
    def floor_configured(self, conf: Optional[dict[str, Any]] = None) -> bool:
        conf = conf if conf is not None else {**self.entry.data, **self.entry.options}
        return bool(
            conf.get(CONF_HP_ENABLED) and conf.get(CONF_FLOOR_ENABLED)
            and (conf.get(CONF_HP_SETPOINT_ENTITY) or "").startswith("climate.")
            and all(conf.get(k) for k in FLOOR_REQUIRED)
        )

    def _qube_entities(self, device_id: Optional[str]) -> dict[str, str]:
        """The Qube device's status and three-way valve sensors, by their
        translation key (as of 2026.11.13) - looked up again every 10 minutes."""
        if not device_id:
            return {}
        cached = getattr(self, "_qube_cache", None)
        now = time.monotonic()
        if cached and cached[0] == device_id and now - cached[1] < 600:
            return cached[2]
        found: dict[str, str] = {}
        try:
            for ent in er.async_entries_for_device(er.async_get(self.hass), device_id):
                if ent.translation_key in (QUBE_STATUS_KEY, QUBE_VALVE_KEY) and not ent.disabled_by:
                    found[ent.translation_key] = ent.entity_id
        except Exception:  # noqa: BLE001 - best effort
            found = {}
        self._qube_cache = (device_id, now, found)
        return found

    def _temp_state(self, entity_id: Optional[str]) -> Optional[float]:
        value = _get_float_state(self.hass, entity_id, default=None) if entity_id else None
        if value is not None:
            st = self.hass.states.get(entity_id)
            if st and st.attributes.get("unit_of_measurement") == "\u00b0F":
                value = (value - 32) / 1.8
        return value

    def _is_on(self, entity_id: Optional[str]) -> Optional[bool]:
        st = self.hass.states.get(entity_id) if entity_id else None
        if st is None or st.state not in ("on", "off"):
            return None
        return st.state == "on"

    async def _async_floor_switch(self, entity_id: str, on: bool) -> None:
        domain = entity_id.split(".", 1)[0]
        await self.hass.services.async_call(domain, "turn_on" if on else "turn_off", {"entity_id": entity_id}, blocking=True)

    def floor_max_return(self) -> float:
        """The highest return setpoint floor control may write (the number
        Floor control maximum return setpoint, as of 2026.10.38)."""
        lo, hi = fc.SP_LIMITS
        return min(max(self.get_number(NUM_FLOOR_MAX_RETURN, hi), lo), hi)

    def floor_min_temperature(self) -> Optional[float]:
        """The minimum floor temperature set on the card (as of 2026.11.45),
        None when off."""
        t = self.get_number(NUM_FLOOR_MIN_TEMP, 0.0)
        return t if t and t > fc.MIN_FLOOR_OFF else None

    def floor_min_effective(self) -> Optional[float]:
        """The minimum floor temperature as it counts now (as of 2026.11.62,
        Timo): the setting, but not while today's mean outdoor temperature is
        at or above the heating limit the day model learned (summer, spring and
        autumn's warm days - the setting stays). Without that limit or a
        forecast: the setting."""
        t = self.floor_min_temperature()
        if t is None or self._floor_min_season.get("heating") is False:
            return None
        return t

    def _floor_min_spec(self, conf: dict[str, Any]) -> Optional[dict[str, Any]]:
        """What the heat pump's planning needs of the minimum floor
        temperature (as of 2026.11.45): set, floor control set up and heating,
        the floor's emission learned. (as of 2026.11.61) `k`: kW per degC
        above the wanted room - the water's emission without a floor sensor,
        the screed's to the room with one (the minimum is the measured floor
        then, `measured` while the sensor has a value). (as of 2026.11.62)
        Only below the heating limit."""
        t = self.floor_min_effective()
        model = self.floor.model or {}
        # (as of 2026.11.70, Timo) only with a floor sensor: the minimum is the
        # measured floor; the planned one (the water's temperature) is gone
        if t is None or not conf.get(CONF_FLOOR_SLAB_ENTITY) or not self.floor_configured(conf) or self.floor_cooling(conf):
            return None
        t_slab = self._temp_state(conf.get(CONF_FLOOR_SLAB_ENTITY))
        if t_slab is None:
            # the sensor gives no value now: the room alone, as without one
            return None
        active = fc.active_model(model, t_slab)
        k = self._floor_min_k(conf, model, active)
        if not active.get("ok") or not k:
            return None
        return {"t": t, "k": k, "measured": True}

    @staticmethod
    def _floor_min_k(conf: dict[str, Any], model: dict[str, Any], active: dict[str, Any]) -> Optional[float]:
        """kW per degC the floor at its minimum gives above the wanted room
        (as of 2026.11.61): with a floor sensor the screed's to the room, else
        the water's (the active emission)."""
        if conf.get(CONF_FLOOR_SLAB_ENTITY):
            return fc.slab_room_conductance(model) or (active.get("u") if active.get("ok") else None)
        return active.get("u") if active.get("ok") else None

    async def _async_floor_setpoint(self, entity_id: str, value: float) -> None:
        # never above the maximum - also when handing the old setpoint back
        value = min(value, self.floor_max_return())
        domain = entity_id.split(".", 1)[0]
        await self.hass.services.async_call(domain, "set_value", {"entity_id": entity_id, "value": value}, blocking=True)

    def floor_cooling(self, conf: Optional[dict[str, Any]] = None) -> bool:
        """The heat pump cools (as of 2026.10.23): the changeover switch is on,
        or the cooling thermostat calls for cooling (hvac_action "cooling" -
        as of 2026.10.24; a cooling thermostat left on "cool" all year with a
        high setpoint doesn't count while it's idle). Floor control then
        leaves the heat pump alone - also its heat demand, which cooling
        uses too."""
        conf = conf if conf is not None else {**self.entry.data, **self.entry.options}
        if self._is_on(conf.get(CONF_FLOOR_COOL_SWITCH_ENTITY)):
            return True
        climate_id = conf.get(CONF_FLOOR_COOL_CLIMATE_ENTITY)
        st = self.hass.states.get(climate_id) if climate_id else None
        return st is not None and st.state not in ("off", "unavailable", "unknown") \
            and st.attributes.get("hvac_action") == "cooling"

    async def async_floor_release(self, conf: Optional[dict[str, Any]] = None) -> None:
        """Hand the heat pump back: the return setpoint as it was before ESS
        Manager took over, heat demand as the thermostat wants it (not while
        the heat pump cools: that heat demand is the cooling's)."""
        conf = conf if conf is not None else {**self.entry.data, **self.entry.options}
        stage = self.floor.stage
        if stage in (fc.MODE_SETPOINT, fc.MODE_FULL) and self.floor.baseline_sp is not None and conf.get(CONF_FLOOR_SETPOINT_ENTITY):
            try:
                await self._async_floor_setpoint(conf[CONF_FLOOR_SETPOINT_ENTITY], self.floor.baseline_sp)
            except Exception as err:  # noqa: BLE001 - best effort
                _LOGGER.warning("ESS Manager (%s): return setpoint not restored: %s", self.entry.title, err)
        if stage == fc.MODE_FULL and conf.get(CONF_FLOOR_DEMAND_ENTITY) and not self.floor_cooling(conf):
            helper = self._is_on(conf.get(CONF_FLOOR_HELPER_ENTITY))
            if helper is not None:
                try:
                    await self._async_floor_switch(conf[CONF_FLOOR_DEMAND_ENTITY], helper)
                except Exception as err:  # noqa: BLE001 - best effort
                    _LOGGER.warning("ESS Manager (%s): heat demand not handed back: %s", self.entry.title, err)
        if stage != fc.MODE_WATCH:
            _LOGGER.info("ESS Manager (%s): floor control - heat pump handed back to the thermostat", self.entry.title)
        self.floor.stage = fc.MODE_WATCH
        self.floor.baseline_sp = None
        # setpoint_since stays (as of 2026.11.33): a hand-back for a moment (an
        # input missing for a cycle, a restart, the thermostat off) doesn't
        # start the response check over - only floor control set to watch does

    def _floor_rc_plan(self, *args: Any) -> Optional[dict[str, Any]]:
        """The heat plan of the next hours (house_rc.plan, as of 2026.11.70)."""
        return house_rc.plan(*args)

    def _floor_targets(self, conf: dict[str, Any], hour0: int, setpoint: Optional[float], attribute: dict[str, Any]) -> Optional[list[float]]:
        """The wanted temperature per hour for floor control: the thermostat's
        setpoint (what's set there by hand counts), with steering on the
        day/night temperatures and buffer plan from the hour-by-hour model
        (after a change by hand from the next day/night switch on)."""
        if setpoint is None:
            return None
        n = 24
        fc_target = ((attribute.get("house_model") or {}).get("forecast") or {}).get("target") or []
        if not self.hp_steering_active(conf) or len(fc_target) < 2:
            return [setpoint] * n
        override = self.hp.steer.get("override_until")
        if override and override > hour0:
            k = min(max(int((override - hour0) // 3600), 1), n)
            return ([setpoint] * k + list(fc_target[k:n]) + [fc_target[-1]] * n)[:n]
        return ([setpoint] + list(fc_target[1:n]) + [fc_target[-1]] * n)[:n]

    async def _async_floor(
        self, conf: dict[str, Any], now: datetime, hour0: int, indoor: Optional[float], hourly: list,
        setpoint: Optional[float], attribute: dict[str, Any],
    ) -> Optional[dict[str, Any]]:
        """One cycle of floor control - see floor_control.py."""
        if not self.floor_configured(conf) or self.floor_cooling(conf):
            # (as of 2026.11.35) ESS Manager doesn't switch the heat demand now
            self.hp.note_ess(now.timestamp(), False)
        if not self.floor_configured(conf):
            if self.floor.stage != fc.MODE_WATCH:
                await self.async_floor_release(conf)
            self.floor.setpoint_since = None
            self.floor.response_passed = None
            return None
        now_ts = now.timestamp()
        if self.floor_cooling(conf):
            # summer: the heat pump cools (its heat demand is the cooling's):
            # the return setpoint back once, then nothing - and nothing learned
            if self.floor.stage != fc.MODE_WATCH:
                await self.async_floor_release(conf)
                _LOGGER.info("ESS Manager (%s): floor control - the heat pump cools, stepping aside", self.entry.title)
            self.floor.sample(now_ts, {"pump": None}, None, None, cooling=True)
            self.floor.cold = False
            return {
                "mode": self.floor_mode, "stage": fc.STAGE_COOLING, "waiting": [],
                "model": self._floor_model_info(self.floor.model or {}, fc.active_model(self.floor.model, None)),
                "min_hours": fc.MIN_EMIT_HOURS, "response": {"n": 0, "err": None, "ok": False, "needed": fc.MIN_RESPONSE_HOURS, "periods": 0,
                             "min_periods": fc.RESPONSE_MIN_PERIODS, "min_hours": fc.MIN_RESPONSE_HOURS},
                "now": {"reason": "cooling"}, "next": [], "select": self.floor_mode_entity_id,
                "recent": [{k: r.get(k) for k in ("h", "th_kwh", "plan_kwh", "sp", "run_s", "room", "slab", "heat_s", "dhw_s")}
                           for r in self.floor.records if r["h"] >= hour0 - 24 * 3600],
            }
        sp_id = conf[CONF_FLOOR_SETPOINT_ENTITY]
        sp_state = self.hass.states.get(sp_id)
        sp_actual = _get_float_state(self.hass, sp_id, default=None)
        readings = {
            "pump": _get_float_state(self.hass, conf.get(CONF_FLOOR_PUMP_ENTITY), default=None),
            "t_sup": self._temp_state(conf.get(CONF_FLOOR_SUPPLY_ENTITY)),
            "t_ret": self._temp_state(conf.get(CONF_FLOOR_RETURN_ENTITY)),
            "t_room": indoor,
            "t_slab": self._temp_state(conf.get(CONF_FLOOR_SLAB_ENTITY)),
            "p_th": _state_in_unit(self.hass, conf.get(CONF_FLOOR_POWER_ENTITY), ("W",), 0.001)
            if _power_w(self.hass, conf.get(CONF_FLOOR_POWER_ENTITY)) is not None else None,
            "sp": sp_actual,
        }
        # the Qube's status and three-way valve (as of 2026.11.13)
        qube = self._qube_entities(conf.get(CONF_FLOOR_QUBE_DEVICE))
        for key, role in (("hp_state", QUBE_STATUS_KEY), ("valve", QUBE_VALVE_KEY)):
            st = self.hass.states.get(qube[role]) if qube.get(role) else None
            # unavailable stays a state: not heating (the device is configured)
            readings[key] = st.state if st is not None else None
        demand_id = conf[CONF_FLOOR_DEMAND_ENTITY]
        demand_on = self._is_on(demand_id)
        helper_on = self._is_on(conf.get(CONF_FLOOR_HELPER_ENTITY))
        # the heat pump heats the floor only while its heat demand is on (as
        # of 2026.10.38): heat outside it is hot water, not the floor's
        readings["demand"] = demand_on
        floor = self.floor
        if self.floor_mode not in (fc.MODE_SETPOINT, fc.MODE_FULL):
            # watch chosen: the response check starts over once it's set higher again
            floor.setpoint_since = None
            floor.response_passed = None
        floor.refit(now_ts)
        # (as of 2026.11.61) the floor's emission when it fits and the floor
        # sensor has a value, else the room's
        learned = floor.model or {}
        model = fc.active_model(learned, readings["t_slab"])
        cop = floor.cop_ratio(self.hp.heat_hist)
        targets = self._floor_targets(conf, hour0, setpoint, attribute)
        p_min = model.get("p_min") or fc.DEFAULT_P_MIN
        p_max = max(model.get("p_max") or p_min * 3, p_min)
        running = fc.compressor_running(readings["hp_state"], readings["valve"], readings["p_th"])
        # (as of 2026.11.70) the floor and the room as the model sees them, every
        # cycle - the heat into the floor is the measured heat while it heats the floor
        rc_p = house_rc.params_of(floor.rc) if floor.rc.get("ok") else None
        q_floor = (readings["p_th"] or 0.0) if (demand_on and readings["valve"] != fc.VALVE_HOT_WATER
                                                 and readings["hp_state"] not in fc.HP_HOT_WATER) else 0.0
        if rc_p is not None:
            row0 = hourly[0] if hourly else (None, None, None)
            floor.rc_state = house_rc.observe(rc_p, floor.rc_state, now_ts - (floor.rc_ts or now_ts), q_floor,
                                              row0[0], row0[2] if len(row0) > 2 else None, indoor)
            floor.rc_ts = now_ts
        else:
            floor.rc_state, floor.rc_ts = None, None
        # (as of 2026.12.10) a change of the wanted temperature: the room follows
        # for hours - the correction and the safety net wait (floor_control.transition_step)
        floor.transition, floor.stable_target, ended = fc.transition_step(
            floor.transition, floor.stable_target, now_ts, setpoint, indoor)
        if ended:
            _LOGGER.info("ESS Manager (%s): floor control - the room followed the new wanted temperature %.1f (%s): "
                         "correction and safety net count again", self.entry.title, setpoint, ended)
        # the heat plan of the next hours (once an hour, or when the target changed):
        # the room nearest the wanted temperature, with its own correction
        plan = None
        if rc_p is not None and targets and floor.rc_state is not None and hourly:
            n = min(house_rc.PLAN_HOURS, len(hourly))
            tg = [targets[k] if k < len(targets) else targets[k % len(targets)] for k in range(n)]
            day_t = max(tg)
            key = [hour0, [round(t, 2) for t in tg], floor.rc_offset]
            if not floor.rc_plan or floor.rc_plan.get("key") != key:
                pl = self._floor_rc_plan(rc_p, floor.rc_state, [r[0] for r in hourly[:n]], [r[2] for r in hourly[:n]],
                                         [t + floor.rc_offset for t in tg], [t < day_t - 0.05 for t in tg], [0.0] * n, p_max)
                floor.rc_plan = {**pl, "key": key, "at": now_ts} if pl else None
            if floor.rc_plan:
                plan = {"q_th": floor.rc_plan["q"], "temps": [indoor] + floor.rc_plan["temps"]}
                tr = floor.transition
                if tr is not None and tr.get("deadline") is None and float(floor.rc_plan.get("at") or 0) >= float(tr["since"]):
                    tr["deadline"] = fc.transition_deadline(tr, int(floor.rc_plan["key"][0]), floor.rc_plan["temps"])
        plan_kw = plan["q_th"][0] if plan and plan["q_th"] else None
        # (as of 2026.12.10) a temporary temperature with an end time: once an hour
        # how long the model takes to warm the house back up (heat_override.py)
        ov = self.hp.override
        if ov and ov.get("until") is not None and rc_p is not None and floor.rc_state is not None and hourly \
                and ov.get("warm_at") != hour0:
            until = float(ov["until"])
            normal = self.hp_schedule(int(until // 3600) * 3600, 1, dt_util.get_default_time_zone(), override=False)[0]
            power, source = ho.measured_power(floor.records, p_max)
            hours = ho.warmup_hours(rc_p, floor.rc_state, [r[0] for r in hourly], [r[2] for r in hourly], power, normal)
            ov.update({"warm_at": hour0, "warm_hours": hours, "warm_from": ho.release_at(until, hours),
                       "power_kw": power, "power_source": source, "normal_c": normal})
        # (as of 2026.11.70) the minimum floor temperature only with a floor sensor:
        # the measured floor watched every cycle, heating while it's too cold;
        # without one floor control steers by the room alone
        t_min = self.floor_min_effective()
        measured = bool(t_min and conf.get(CONF_FLOOR_SLAB_ENTITY) and readings["t_slab"] is not None)
        floor.cold = fc.floor_cold(floor.cold, readings["t_slab"], t_min) if measured else False
        # while the minimum asks for heat the too-warm limit is 2 degC (Timo)
        min_band = floor.cold if measured else False
        # the model may steer once it fits the house (it replaces the old self-check)
        house_ok = rc_p is not None and plan_kw is not None
        response = fc.response_check(floor.records, floor.setpoint_since)
        # (as of 2026.12.13) once passed the response check stays passed until
        # floor control is set to watch: in full the target power is the plan,
        # often below what the compressor can run at, so full hours don't
        # count (they aren't recorded with a target) and the check has nothing
        # left to measure - recomputed, it lost full when the last return
        # setpoint stage hours left the 21 days of records.  Full hours since
        # the check started (from before this was kept) count as passed.
        if floor.setpoint_since is not None and floor.response_passed is None:
            if response["ok"]:
                floor.response_passed = {"at": now_ts, "err": response["err"], "source": "check"}
            else:
                first = self.hp.first_ess_hour(floor.setpoint_since)
                if first is not None:
                    floor.response_passed = {"at": first, "err": None, "source": "full_hours"}
        response = {**response, "passed": floor.response_passed}
        response_ok = response["ok"] or floor.response_passed is not None
        inputs_ok = (
            all(readings[k] is not None for k in ("pump", "t_sup", "t_ret", "t_room", "p_th", "sp"))
            and demand_on is not None and helper_on is not None and (plan_kw is not None or not house_ok)
        )
        stage, waiting = fc.effective_stage(self.floor_mode, bool(model.get("ok")), response_ok, house_ok, inputs_ok)
        # the safety net (as of 2026.11.70): the room far off the wanted for hours
        # while the plan steers - back to the thermostat for the rest of the day
        if floor.fallback_until is not None and now_ts >= floor.fallback_until:
            floor.fallback_until = None
        if floor.transition is not None:
            floor.bad, tripped = {}, None
        else:
            floor.bad, tripped = fc.comfort_watch(floor.bad if floor.stage == fc.MODE_FULL else {}, now_ts, indoor, setpoint)
        if tripped and floor.stage == fc.MODE_FULL and floor.fallback_until is None:
            floor.fallback_until = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(),
                                                    tzinfo=now.tzinfo).timestamp()
            _LOGGER.warning("ESS Manager (%s): floor control - the room stays too %s (%.1f, wanted %.1f): "
                            "the thermostat switches the heat pump until midnight", self.entry.title,
                            tripped, indoor, setpoint)
            floor.bad = {}
        if stage == fc.MODE_FULL and floor.fallback_until is not None:
            stage, waiting = fc.MODE_SETPOINT, [*waiting, "comfort"]
        # the thermostat switched off (as of 2026.10.25): no heating wanted -
        # the heat pump goes back to the thermostat (whose helper is off then)
        thermostat = self.hass.states.get(conf.get(CONF_HP_SETPOINT_ENTITY) or "")
        if thermostat is not None and thermostat.state == "off":
            stage, waiting = fc.MODE_WATCH, ["thermostat_off"]

        prev = floor.stage
        if stage == fc.MODE_FULL and prev != fc.MODE_FULL:
            # start from what the heat pump does now - (as of 2026.11.72) a heat
            # demand found on (after a restart, or from the thermostat) isn't a run
            # ESS Manager just started: no minimum run or pause held for it, it
            # ends at once when nothing is owed (it kept a needless run going for
            # 45 minutes after each restart)
            # (as of 2026.11.73) the heat owed kept from before a short break (a
            # restart, an update): a run the restart cut into goes on
            recent = floor.ctl.get("last") is not None and now_ts - float(floor.ctl["last"]) <= 900
            keep = float(floor.ctl.get("debt") or 0.0) if recent else 0.0
            floor.ctl.update({"on": bool(demand_on), "since": now_ts - max(fc.MIN_RUN_S, fc.MIN_OFF_S),
                              "debt": keep, "last": now_ts})
        # (as of 2026.11.75) heat into hot water (the Qube's status or its valve)
        # isn't delivered to the floor - the heat owed runs on, the floor gets it
        # as soon as the heat pump is back on the floor
        hot_water = readings["valve"] == fc.VALVE_HOT_WATER or readings["hp_state"] in fc.HP_HOT_WATER
        delivered = (readings["p_th"] or 0.0) if (demand_on is not False and not hot_water) else 0.0
        step = fc.control_step(floor.ctl, now_ts, plan_kw or 0.0, delivered, indoor, setpoint, p_min, p_max,
                               floor_cold=floor.cold, min_band=min_band)

        # the return setpoint: the target power while running (full), the
        # planned power while the thermostat switches (setpoint stage)
        if stage == fc.MODE_FULL:
            p_sp = step["p_target"] if step["on"] else min(max(plan_kw or 0.0, p_min), p_max)
        else:
            p_sp = min(max(plan_kw or 0.0, p_min), p_max)
        # the room lagging behind: more power (full at 1.2 degC too cold)
        p_sp = fc.comfort_power(p_sp, indoor, setpoint, p_min, p_max)
        lo, hi = fc.SP_LIMITS
        hi = self.floor_max_return()
        if sp_state is not None:
            lo = max(lo, _float_or(sp_state.attributes.get("min"), lo))
            hi = min(hi, _float_or(sp_state.attributes.get("max"), hi))
        sp_step = _float_or(sp_state.attributes.get("step"), 0.5) if sp_state is not None else 0.5
        t_ref = readings["t_slab"] if model.get("slab") and readings["t_slab"] is not None else indoor
        sp_planned = fc.return_setpoint(model, p_sp, t_ref, lo, hi, sp_step) if t_ref is not None else None
        sp_min = None
        # a COMFORT_BAND too cold: never below the setpoint the heat pump had before
        if (sp_planned is not None and floor.baseline_sp is not None and indoor is not None and setpoint is not None
                and setpoint - indoor >= fc.COMFORT_BAND):
            sp_planned = min(max(sp_planned, floor.baseline_sp), hi)
        sp_goal = sp_planned
        # (as of 2026.11.70) while the compressor runs the setpoint follows the
        # return - never below it plus the margin - so the heat pump runs on
        # until the heat demand ends instead of stopping and starting again;
        # a stop by itself all the same raises the margin a step
        short = fc.short_cycle(floor.was_running, running, demand_on, readings["hp_state"], readings["valve"])
        today = now.date().isoformat()
        if floor.runs.get("d") != today:
            floor.runs = {"d": today, "starts": 0, "short": 0}
        if running and not floor.was_running:
            floor.runs["starts"] += 1
        if floor.was_running and not running and readings["valve"] != fc.VALVE_HOT_WATER:
            if short:
                floor.runs["short"] += 1
                _LOGGER.info("ESS Manager (%s): floor control - the heat pump stopped by itself (return %.1f, "
                             "setpoint %s) - margin above the return now %.1f", self.entry.title,
                             readings["t_ret"] or 0.0, sp_actual, fc.next_margin(floor.ret_margin, True, sp_step))
            floor.ret_margin = fc.next_margin(floor.ret_margin, short, sp_step)
        floor.was_running = running
        if running and stage in (fc.MODE_SETPOINT, fc.MODE_FULL):
            sp_planned = fc.follow_return(sp_planned, readings["t_ret"], floor.ret_margin, sp_step, lo, hi)
        # the target's own correction (as of 2026.11.70): the room's error over
        # the day's hours while the plan steers, half of it taken off the next day
        day = floor.rc_day
        if day.get("d") != today:
            if day.get("s", 0) >= 6 * 3600:
                floor.rc_offset = house_rc.next_offset(floor.rc_offset, day["sum"] / day["s"])
                _LOGGER.info("ESS Manager (%s): floor control - the room was %+.2f degC off on %s: target correction %+.2f",
                             self.entry.title, day["sum"] / day["s"], day.get("d"), floor.rc_offset)
            floor.rc_day = day = {"d": today, "sum": 0.0, "s": 0.0, "last": now_ts, "hw_end": day.get("hw_end")}
        # (as of 2026.11.77) hot water (a hot-water or anti-legionella run) and
        # the catching up after it aren't the model's error: those minutes don't
        # count - until the room is back within LOW_ROOM_C of the wanted
        # temperature, at most HW_RECOVER_S after the hot water ended
        if hot_water:
            day["hw_end"] = now_ts + fc.HW_RECOVER_S
        elif day.get("hw_end") is not None and (
                now_ts >= day["hw_end"] or (indoor is not None and setpoint is not None
                                            and indoor >= setpoint - fc.LOW_ROOM_C - 1e-6)):
            day["hw_end"] = None
        dt_day = min(max(now_ts - (day.get("last") or now_ts), 0.0), 300.0)
        if stage == fc.MODE_FULL and indoor is not None and setpoint is not None and 7 <= now.hour < 23:
            if hot_water or day.get("hw_end") is not None:
                day["skip_s"] = day.get("skip_s", 0.0) + dt_day
            elif floor.transition is not None:
                day["change_s"] = day.get("change_s", 0.0) + dt_day
            else:
                day["sum"] = day.get("sum", 0.0) + (indoor - setpoint) * dt_day
                day["s"] = day.get("s", 0.0) + dt_day
        day["last"] = now_ts

        # stage changes
        if stage in (fc.MODE_SETPOINT, fc.MODE_FULL) and prev == fc.MODE_WATCH:
            floor.baseline_sp = sp_actual
            floor.setpoint_since = floor.setpoint_since or now_ts
            _LOGGER.info("ESS Manager (%s): floor control - %s (return setpoint was %s)", self.entry.title, stage, sp_actual)
        if stage == fc.MODE_WATCH and prev != fc.MODE_WATCH:
            await self.async_floor_release(conf)
            prev = fc.MODE_WATCH
        elif prev == fc.MODE_FULL and stage == fc.MODE_SETPOINT and helper_on is not None and demand_on != helper_on:
            await self._async_floor_switch(demand_id, helper_on)
            _LOGGER.info("ESS Manager (%s): floor control - heat demand back to the thermostat", self.entry.title)
        floor.stage = stage
        # (as of 2026.11.35) the hours ESS Manager switches the heat demand itself,
        # for the house model's self-check and forecast
        self.hp.note_ess(now_ts, stage == fc.MODE_FULL, 0.0)

        # what's sent
        if stage in (fc.MODE_SETPOINT, fc.MODE_FULL) and sp_planned is not None and sp_actual is not None:
            due = now_ts - floor.last_sp_ts >= fc.SP_WRITE_EVERY_S or prev == fc.MODE_WATCH
            # up straight away while running (the return must not get above it)
            due = due or (running and sp_planned > sp_actual)
            if abs(sp_planned - sp_actual) >= sp_step / 2 and due:
                await self._async_floor_setpoint(sp_id, sp_planned)
                floor.last_sp_ts = now_ts
                floor.last_sp = sp_planned
        if stage == fc.MODE_FULL and demand_on is not None and demand_on != step["on"]:
            await self._async_floor_switch(demand_id, step["on"])
            _LOGGER.info("ESS Manager (%s): floor control - heat demand %s (%s)", self.entry.title,
                         "on" if step["on"] else "off", step["reason"])

        # (as of 2026.12.13) the target power recorded for the response check only
        # in the return setpoint stage proper - not in full, not while the safety
        # net has the thermostat switch
        p_rec = p_sp if (stage == fc.MODE_SETPOINT and "comfort" not in waiting
                         and readings["pump"] is not None) else None
        floor.sample(now_ts, readings, p_rec, plan_kw)

        # for the card: the next 12 hours as planned, the last 24 as measured
        nxt = []
        if plan:
            for i, q in enumerate(plan["q_th"][:12]):
                sp_i = fc.return_setpoint(model, min(max(q, p_min), p_max), t_ref, lo, hi, sp_step) if (t_ref is not None and q > 0.05) else None
                if sp_i is not None and sp_min is not None:
                    sp_i = max(sp_i, sp_min)
                nxt.append({"h": hour0 + i * 3600, "kwh": q, "sp": sp_i, "temp": plan["temps"][i + 1] if i + 1 < len(plan["temps"]) else None})
        recent = [
            {k: r.get(k) for k in ("h", "th_kwh", "plan_kwh", "sp", "run_s", "room", "slab", "heat_s", "dhw_s")}
            for r in floor.records if r["h"] >= hour0 - 24 * 3600
        ]
        return {
            "mode": self.floor_mode,
            "stage": stage,
            "waiting": waiting,
            "model": self._floor_model_info(learned, model),
            "min_hours": fc.MIN_EMIT_HOURS,
            "response": {**response, "min_hours": response.get("needed", fc.MIN_RESPONSE_HOURS)},
            "house_ok": house_ok,
            # (as of 2026.11.70) the floor-and-room model floor control steers by
            "rc": {
                "ok": bool(floor.rc.get("ok")), "reason": floor.rc.get("reason"), "day": floor.rc.get("day"),
                "params": floor.rc.get("params"), "check": floor.rc.get("check"), "rmse_24h_c": floor.rc.get("rmse_24h_c"),
                "n": floor.rc.get("n"), "state": floor.rc_state, "offset_c": floor.rc_offset,
                "day_error_c": round(floor.rc_day["sum"] / floor.rc_day["s"], 3) if floor.rc_day.get("s") else None,
                "day_skipped_h": round(floor.rc_day.get("skip_s", 0.0) / 3600, 2),
                "day_change_h": round(floor.rc_day.get("change_s", 0.0) / 3600, 2),
                "transition": dict(floor.transition) if floor.transition else None,
                "stable_target_c": floor.stable_target,
                "plan": {k: (floor.rc_plan or {}).get(k) for k in ("q", "temps", "at")} if floor.rc_plan else None,
                "return_margin_c": floor.ret_margin, "runs_today": dict(floor.runs),
                "fallback_until": floor.fallback_until, "too_cold_since": floor.bad.get("cold"),
                "too_warm_since": floor.bad.get("warm"),
            },
            "cop": cop,
            "now": {
                "plan_kw": plan_kw, "p_target": step["p_target"], "would_heat": step["on"], "reason": step["reason"],
                "debt_kwh": step["debt"], "demand_on": demand_on, "thermostat_on": helper_on,
                "sp": sp_actual, "sp_planned": sp_planned, "sp_goal": sp_goal, "compressor_running": running,
                "baseline_sp": floor.baseline_sp,
                **{k: readings[k] for k in ("pump", "t_sup", "t_ret", "t_slab", "p_th", "hp_state", "valve")},
                "target": setpoint, "room": indoor,
            },
            "next": nxt,
            "recent": recent,
            "select": self.floor_mode_entity_id,
            "max_return": getattr(self._numbers.get(NUM_FLOOR_MAX_RETURN), "entity_id", None),
            "max_return_c": hi,
            "min_floor": self._floor_min_info(conf, learned, model, targets, hourly, readings["t_slab"], sp_min,
                                              measured, min_band),
        }

    @staticmethod
    def _floor_model_info(learned: dict[str, Any], active: dict[str, Any]) -> dict[str, Any]:
        """The emission for the card and diagnostics (as of 2026.11.61): the one
        in use (its keys as before, `ref` room / slab and why), and both fits."""
        out = {k: active.get(k) for k in ("u", "delta", "p_min", "p_max", "n", "err", "ok", "slab", "ref", "ref_reason")}
        out["room_fit"] = {k: learned.get(k) for k in ("u", "err", "n", "ok")}
        out["slab_fit"] = dict(learned.get("slab_fit") or {})
        return out

    def _floor_min_info(self, conf: dict[str, Any], learned: dict[str, Any], model: dict[str, Any],
                        targets: Optional[list[float]], hourly: list, t_slab: Optional[float],
                        sp_min: Optional[float], measured: bool = False, min_band: bool = False) -> dict[str, Any]:
        """The card's minimum floor temperature (as of 2026.11.45): the setting,
        and the temperature above which the house would get warmer than wanted
        the next 24 hours - the floor held there gives off more than the house
        loses (house model, at the forecast weather and wanted temperatures).
        (as of 2026.11.61) `mode` measured (floor sensor) / planned, the
        measured floor and whether it's too cold, the 2 degC comfort limit."""
        t = self.floor_min_temperature()
        t_eff = self.floor_min_effective()
        k = self._floor_min_k(conf, learned, model)
        out: dict[str, Any] = {
            "entity": getattr(self._numbers.get(NUM_FLOOR_MIN_TEMP), "entity_id", None),
            "t_c": t, "limit_c": None, "target_c": None, "too_warm": False, "sp_min": sp_min,
            "active": self.hp.floor_min is not None,
            "sensor": bool(conf.get(CONF_FLOOR_SLAB_ENTITY)),
            # (as of 2026.11.70) only with a floor sensor: "no_sensor" without one
            "mode": (("measured" if measured else ("no_sensor" if not conf.get(CONF_FLOOR_SLAB_ENTITY) else "sensor_unavailable"))
                     if t_eff is not None else ("off_season" if t is not None else None)),
            "season": dict(self._floor_min_season),
            "t_slab": t_slab, "floor_cold": self.floor.cold, "k": k,
            "comfort_band_c": fc.MIN_FLOOR_COMFORT_BAND if min_band else fc.COMFORT_BAND,
        }
        house = self.hp.house or {}
        n = min(len(targets or []), len(hourly or []), fc.MIN_FLOOR_HOURS)
        if not n or not k or not house.get("model"):
            return out
        need = heatpump_house.steady_heat(house["model"], house.get("cop"), hourly[:n], targets[:n])
        limit = fc.min_floor_limit({"u": k}, list(targets[:n]), need)
        out["limit_c"] = limit
        out["target_c"] = round(sum(targets[:n]) / n, 1)
        out["too_warm"] = bool(t is not None and limit is not None and t > limit)
        return out

    async def _async_set_climate(self, entity_id: str, temperature: float) -> None:
        await self.hass.services.async_call(
            "climate", "set_temperature", {"entity_id": entity_id, "temperature": temperature}, blocking=True
        )

    async def _async_heat_pump(
        self, conf: dict[str, Any], now: datetime, merged_solar_points: list, prices: Optional[dict[str, list[float]]] = None
    ) -> tuple[list[float], dict[str, Any]]:
        tz = dt_util.get_default_time_zone()
        today = now.astimezone(tz).date()
        meter = hp_meter(conf)
        key = self._hp_key(conf)
        if self.hp.key != key:
            self.hp.reset(key)
            self._hp_backfill_tried_at = None
        # the heat demand and the thermostat's current temperature of the last
        # days: after a start and daily - before the journal, whose rows use
        # them; again right away when the demand source changed
        demand_kind = self._hp_demand_source(conf)[1]
        if demand_kind and self.hp.set_demand_source(demand_kind):
            self._hp_demand_day = None
        if self._hp_demand_day != today.isoformat() and now.timestamp() >= self._hp_demand_retry:
            self._hp_demand_day = today.isoformat()
            try:
                await self._async_hp_demand(conf, now, tz)
            except Exception as err:  # noqa: BLE001 - the recorder's history is optional here
                # (2026.11.28) visible, and tried again in 30 minutes
                _LOGGER.warning("ESS Manager (%s): thermostat history not read: %s: %s",
                                self.entry.title, type(err).__name__, err)
                self._thermo_read = {"at": now.isoformat(timespec="seconds"), "error": f"{type(err).__name__}: {err}"}
                self._hp_demand_day = None
                self._hp_demand_retry = now.timestamp() + 1800
        # the journal: two years of statistics once, then yesterday every day
        try:
            indoor_src = self._hp_indoor_source(conf)[0] or ""
            empty = not self.hp.journal or not any(r.get("e") is not None for r in self.hp.journal)
            if empty or self.hp.rows_src != indoor_src:
                # (also once with another indoor sensor - or as of 2026.10.17
                # the indoor temperature per day in the rows: refilled, the
                # live records stay)
                if self._hp_backfill_tried_at is None or now - self._hp_backfill_tried_at > timedelta(hours=1):
                    self._hp_backfill_tried_at = now
                    rows = await self._async_hp_rows(conf, today - timedelta(days=heatpump.JOURNAL_DAYS), today - timedelta(days=1), tz)
                    if not empty:
                        self.hp.forget_indoor()
                    self.hp.merge(rows, today)
                    self.hp.stats_day = today.isoformat()
                    self.hp.rows_src = indoor_src
                    _LOGGER.info("ESS Manager (%s): heat pump journal filled with %d days of statistics", self.entry.title, len(rows))
            elif self.hp.stats_day != today.isoformat() and (now.timestamp() - self.hp.stats_tried_at) > 900:
                self.hp.stats_tried_at = now.timestamp()
                rows = await self._async_hp_rows(conf, today - timedelta(days=3), today - timedelta(days=1), tz)
                self.hp.merge(rows, today)
                if any(r["d"] == (today - timedelta(days=1)).isoformat() for r in rows):
                    self.hp.stats_day = today.isoformat()
        except Exception as err:  # noqa: BLE001 - the recorder is needed for this, planning goes on without
            _LOGGER.debug("ESS Manager: heat pump statistics not read: %s", err)
        # the house's cooling rate: once a day
        other_sensor = bool(self.hp.thermal) and self.hp.thermal.get("src") != self._hp_indoor_source(conf)[0]
        # (as of 2026.11.11) also when the house model's inputs or its version changed - a heat
        # meter set in Configure, a new model - instead of the next day
        house_key = self._hp_house_key(conf)
        if conf.get(CONF_HP_HOURLY_ENABLED) and (self.hp.house or {}).get("key") != house_key:
            other_sensor = True
        if (self.hp.thermal_day != today.isoformat() or other_sensor) and (now.timestamp() - self._hp_thermal_tried_at) > 3600:
            self._hp_thermal_tried_at = now.timestamp()
            try:
                await self._async_hp_thermal(conf, today, tz)
            except Exception as err:  # noqa: BLE001 - as above
                _LOGGER.debug("ESS Manager: house cooling not learned: %s", err)
        elif (conf.get(CONF_HP_HOURLY_ENABLED) and self.floor_configured(conf)
              and self.floor.rc.get("day") != today.isoformat()
              and (now.timestamp() - self._floor_rc_tried_at) > 3600):
            # (as of 2026.11.70) the day's house fit came from the store (a restart):
            # floor control's model learned on its own - not waiting for midnight
            self._floor_rc_tried_at = now.timestamp()
            try:
                inp = await self._async_hp_inputs(conf, today, tz)
                if inp is not None:
                    await self._async_floor_rc_fit(conf, inp, await self._async_hp_hourly_inputs(inp), today)
            except Exception as err:  # noqa: BLE001 - as above
                _LOGGER.debug("ESS Manager: floor and room model not learned: %s", err)
        # today's live readings
        day_start = dt_util.start_of_local_day(now)
        sun_today = sum(v or 0.0 for v in forecasting.build_solar_forecast(merged_solar_points, day_start, 24))
        outdoor = conf.get(CONF_HP_OUTDOOR_ENTITY)
        t_out = _get_float_state(self.hass, outdoor, default=None) if outdoor else None
        if t_out is not None and outdoor:
            st = self.hass.states.get(outdoor)
            if st and st.attributes.get("unit_of_measurement") == "\u00b0F":
                t_out = (t_out - 32) / 1.8
        wind = None
        if conf.get(CONF_HP_WIND_ENTITY):
            st = self.hass.states.get(conf[CONF_HP_WIND_ENTITY])
            wind = _get_float_state(self.hass, conf[CONF_HP_WIND_ENTITY], default=None)
            if wind is not None and st:
                wind *= WIND_FACTORS.get(st.attributes.get("unit_of_measurement") or "m/s", 1.0)
        wind_dir = _get_float_state(self.hass, conf.get(CONF_HP_WIND_DIR_ENTITY), default=None) if conf.get(CONF_HP_WIND_DIR_ENTITY) else None
        # (as of 2026.11.54) without wind sensors of its own: the weather entity's
        # current wind speed and direction
        weather_wind = self._hp_weather_wind(conf)
        if weather_wind is not None:
            if not conf.get(CONF_HP_WIND_ENTITY):
                wind = weather_wind[0]
            if not conf.get(CONF_HP_WIND_DIR_ENTITY):
                wind_dir = weather_wind[1]
        await self._async_hp_wind_backfill(conf, now)
        hour_now = int(now.timestamp()) // 3600
        if hour_now != self._hp_wind_fill_hour:
            self._hp_wind_fill_hour = hour_now
            self.hp.fill_wind_days(tz)
        setpoint = self._hp_setpoint(conf)
        indoor_id, from_stats = self._hp_indoor_source(conf)
        indoor = None
        if indoor_id and from_stats:
            indoor = _get_float_state(self.hass, indoor_id, default=None)
            st = self.hass.states.get(indoor_id)
            if indoor is not None and st and st.attributes.get("unit_of_measurement") == "\u00b0F":
                indoor = (indoor - 32) / 1.8
        elif indoor_id:
            st = self.hass.states.get(indoor_id)
            indoor = self._climate_temp(st.attributes.get("current_temperature")) if st else None
        demand = self._hp_demand_now(conf)
        heat_ids, _ = hp_energy_entities(conf)
        heat_vals = [_state_in_unit(self.hass, e, ("Wh",), 0.001) for e in heat_ids]
        heat_kwh = sum(heat_vals) if heat_vals and all(v is not None for v in heat_vals) else None
        self.hp.sample(now, tz, t_out, wind, wind_dir, setpoint, indoor, sun_today, demand, heat_kwh)
        # forecast
        weather = await self._async_hp_weather(conf, now, tz)
        sun_by_day: dict[str, float] = {}
        hourly_sun = forecasting.build_solar_forecast(merged_solar_points, day_start, 24 * 7)
        for i, v in enumerate(hourly_sun):
            d = (day_start + timedelta(hours=i)).astimezone(tz).date().isoformat()
            sun_by_day[d] = round(sun_by_day.get(d, 0.0) + (v or 0.0), 2)
        hour0 = int(now.replace(minute=0, second=0, microsecond=0).timestamp())
        offset = max(int((hour0 - day_start.timestamp()) // 3600), 0)
        hourly = heatpump.hourly_weather(
            self._hp_hourly, weather, hour0, FORECAST_HOURS, tz, self._hp_wind_factor, hourly_sun[offset:]
        )
        gp = (self.hp.house or {}).get("gains_profile")
        if gp and len(gp) == 24:
            # the house's own electricity per hour ahead (as of 2026.11.11): its usual amount at that hour
            hourly = [(*row, gp[datetime.fromtimestamp(hour0 + i * 3600, tz).hour]) for i, row in enumerate(hourly)]
        # on a worker thread (as of 2026.10.20): the energy signature's fit (a
        # grid search over up to two years of days), the forecast and the
        # hour-by-hour model are pure Python and too heavy for the event loop
        # on a small machine - the arguments are all gathered here first
        steering = self.hp_steering_active(conf)
        # (as of 2026.12.10) a temporary temperature: ends with steering off, at
        # its end time or when the warm-up has to start
        if self.hp.override:
            why = "steering off" if not steering else ho.due(self.hp.override, now.timestamp())
            if why:
                self._hp_override_end(why)
        # the minimum floor temperature in floor control's plans (as of 2026.11.45),
        # (as of 2026.11.62) only below the heating limit (today's mean outdoor)
        t_day = (weather.get(today.isoformat()) or {}).get("t") if isinstance(weather, dict) else None
        tb = (self.hp.model or {}).get("tb")
        self._floor_min_season = {
            "t_out_c": round(t_day, 1) if t_day is not None else None,
            "balance_c": round(tb, 1) if tb is not None else None,
            "heating": (t_day < tb) if (t_day is not None and tb is not None) else None,
        }
        self.hp.floor_min = self._floor_min_spec(conf)
        total, attribute, used = await self.hass.async_add_executor_job(functools.partial(
            self.hp.compute,
            meter, now, tz, hour0, FORECAST_HOURS, weather, sun_by_day,
            int(conf.get(CONF_USAGE_LOOKBACK_WEEKS, DEFAULT_USAGE_LOOKBACK_WEEKS)), setpoint, with_cooling=True,
            indoor=indoor, hourly_weather=hourly, prices=prices,
            steering=steering,
            schedule=self.hp_schedule(hour0, 48, tz) if steering else None,
            buffer_delta=0.0 if self.hp.override else self.get_number(NUM_HP_BUFFER_DELTA, 1.0),
            hourly_model=bool(conf.get(CONF_HP_HOURLY_ENABLED)),
        ))
        subtract = used and meter != HP_METER_NONE
        if subtract != self.hp.subtract:
            # the usage history has to leave the heat pump out (or take it
            # back): recomputed next cycle, until then nothing is doubled
            self.hp.subtract = subtract
            self.invalidate_usage_forecast()
        if meter != HP_METER_NONE and not self._usage_hp_subtracted:
            total = None
        attribute["weather_days"] = len(weather)
        try:
            await self._async_hp_steer(conf, now, tz, attribute)
        except Exception as err:  # noqa: BLE001 - a thermostat that refuses: the planning goes on
            _LOGGER.warning("ESS Manager (%s): thermostat not set: %s", self.entry.title, err)
        if "house_model" in attribute:
            attribute["house_model"]["steer"] = dict(self.hp.steer)
            attribute["house_model"]["controls"] = self._hp_controls()
        try:
            attribute["floor"] = await self._async_floor(conf, now, hour0, indoor, hourly, setpoint, attribute)
        except Exception as err:  # noqa: BLE001 - floor control must never stop the planning
            _LOGGER.warning("ESS Manager (%s): floor control skipped this cycle: %s", self.entry.title, err)
        if "house_model" in attribute:
            # (as of 2026.12.10) after floor control: it works out the warm-up
            attribute["house_model"]["override"] = dict(self.hp.override) if self.hp.override else None
            attribute["house_model"]["override_last"] = self.hp.override_last
        total = self._hp_total_from_floor(total, attribute, meter, hour0, hourly, tz)
        return total, attribute

    def _hp_total_from_floor(self, total: Optional[list[float]], attribute: dict[str, Any], meter: str,
                             hour0: int, hourly: list, tz: Any) -> Optional[list[float]]:
        """(as of 2026.11.76) floor control in Full switches the heat pump by the
        floor-and-room model's plan: the heat pump's electricity of the hours that
        plan covers is its planned heat over the COP (with a total meter plus the
        day model's base - hot water, standby), not the day model spread over the
        hours. The card's day totals follow; past the plan the day model stays."""
        fl = attribute.get("floor") or {}
        plan = self.floor.rc_plan
        if (not total or meter == HP_METER_NONE or not attribute.get("used") or fl.get("stage") != fc.MODE_FULL
                or not plan or (plan.get("key") or [None])[0] != hour0 or not plan.get("q")):
            return total
        copm = (self.hp.house or {}).get("cop")
        base = 0.0
        if meter == HP_METER_TOTAL:
            coef = (self.hp.model or {}).get("coef") or [0.0]
            base = max(coef[0], 0.0) / 24.0
        out = list(total)
        per_day: dict[str, float] = {}
        n = min(len(plan["q"]), len(out), len(hourly))
        for i in range(n):
            t_out = hourly[i][0] if hourly[i] else None
            cop = heatpump_house.cop_at(copm, t_out) if copm else (fl.get("cop") or fc.DEFAULT_COP)
            v = round(base + max(float(plan["q"][i]), 0.0) / max(cop, 1.0), 3)
            d = datetime.fromtimestamp(hour0 + i * 3600, tz).date().isoformat()
            per_day[d] = per_day.get(d, 0.0) + (v - out[i])
            out[i] = v
        for day in attribute.get("days") or []:
            if day.get("kwh") is not None and day.get("date") in per_day:
                day["kwh"] = round(max(day["kwh"] + per_day[day["date"]], 0.0), 2)
        if attribute.get("total_kwh") is not None:
            attribute["total_kwh"] = round(sum(d["kwh"] for d in attribute.get("days") or [] if d.get("kwh") is not None), 2)
        attribute["forecast_120h"] = out
        attribute["forecast_source"] = {"kind": "floor_plan", "hours": n}
        return out

    # -- usage forecast sources ---------------------------------------------------
    async def _async_get_measured_usage_forecast(self, conf: dict[str, Any], now: datetime) -> list[float]:
        """The h0..h120 usage forecast, read directly from one or more
        home-energy-consumption sensors instead of derived from the
        solar/import/export/battery energy-balance identity - see
        usage_forecast.compute_usage_forecast_from_consumption for why this
        is a separate, simpler path (no derivation, so none of the
        cross-sensor resolution mismatches the calculated identity can run
        into). Cached and recomputed once per hour, like the Energy
        dashboard source below; not enough history/data yet -> falls back to
        zeros or the last good cache.
        """
        stale = self._usage_forecast_cache is None or usage_cache_is_stale(
            self._usage_forecast_computed_at, now
        )
        if not stale:
            return self._usage_forecast_cache

        consumption_entities = [e for e in conf.get(CONF_USAGE_CONSUMPTION_ENTITIES, []) or [] if e]
        lookback_weeks = int(conf.get(CONF_USAGE_LOOKBACK_WEEKS, DEFAULT_USAGE_LOOKBACK_WEEKS))

        if not consumption_entities:
            # Nothing configured yet (e.g. mid-setup) - fall back to zeros
            # rather than failing the whole coordinator update over it.
            self._usage_forecast_cache = [0.0] * FORECAST_HOURS
            self._usage_forecast_computed_at = now
            self._set_usage_history([HISTORY_NONE] * FORECAST_HOURS, lookback_weeks)
            return self._usage_forecast_cache

        base_hour = now.replace(minute=0, second=0, microsecond=0)
        # Backward-looking range: every
        # historical sample this feature ever looks up falls somewhere in
        # [now - lookback_weeks - 1h, now + 1h], since it only ever looks
        # backward regardless of how far forward the forecast itself
        # projects.
        range_start = base_hour - timedelta(weeks=lookback_weeks, hours=1)
        range_end = base_hour + timedelta(hours=1)
        ev_entity = ev_energy_entity(conf)
        if ev_entity:
            # the car's sessions are looked up per whole local day
            range_start -= timedelta(days=1)
        hp_ids = self._hp_subtract_ids(conf)

        try:
            hourly_sums = await async_fetch_hourly_sums(
                self.hass, [*consumption_entities, *([ev_entity] if ev_entity else []), *hp_ids], range_start, range_end
            )
        except Exception as err:  # noqa: BLE001 - a statistics/DB hiccup shouldn't fail the whole update
            _LOGGER.warning("ESS Manager: could not fetch usage-forecast statistics: %s", err)
            if self._usage_forecast_cache is not None:
                return self._usage_forecast_cache
            self._set_usage_history([HISTORY_NONE] * FORECAST_HOURS, lookback_weeks)
            self._usage_missing = True
            return [0.0] * FORECAST_HOURS

        self._usage_forecast_cache, hour_sources = compute_usage_forecast_from_consumption_detailed(
            hourly_sums,
            consumption_entities,
            now,
            FORECAST_HOURS,
            lookback_weeks,
            subtract_entities=[*([ev_entity] if ev_entity else []), *hp_ids] or None,
            week_weights=self.acc.week_weights(lookback_weeks),
        )
        self._usage_hp_subtracted = bool(hp_ids)
        if ev_entity:
            self.ev.history = ev_hourly_history(
                hourly_sums, [ev_entity], None, [], int(range_start.timestamp()), int(base_hour.timestamp())
            )
        self._usage_forecast_computed_at = now
        self._usage_missing = False
        self._set_usage_history(hour_sources, lookback_weeks)
        return self._usage_forecast_cache

    async def _async_short_term(
        self, conf: dict[str, Any], usage_source: Any, now: datetime, usage: list[float]
    ) -> tuple[list[float], list[float]]:
        """The short-term correction (as of 2026.11.33, see
        usage_forecast.short_term_offset): the forecast each hour had at its
        start is kept; once the last three hours are complete their measured
        usage (the same identity, the car and a separately metered heat pump
        left out like the forecast does) is read, and the difference per hour
        goes onto the coming hours, fading out over six. Returns (the
        forecast, what was added per hour)."""
        base = int(now.replace(minute=0, second=0, microsecond=0).timestamp())
        if usage:
            self._usage_seen.setdefault(base, float(usage[0]))
        keep = base - 8 * 3600
        self._usage_seen = {h: v for h, v in self._usage_seen.items() if h >= keep}
        self._usage_measured = {h: v for h, v in self._usage_measured.items() if h >= keep}
        hours = [base - k * 3600 for k in range(SHORT_HOURS, 0, -1)]
        if all(h in self._usage_seen for h in hours):
            missing = [h for h in hours if h not in self._usage_measured]
            # a just-ended hour's statistic lands a few minutes after the hour: tried every 5 minutes
            if missing and (self._usage_measured_at is None or now - self._usage_measured_at >= timedelta(minutes=5)):
                self._usage_measured_at = now
                terms = self._usage_terms(conf, usage_source)
                if terms:
                    subtract = [e for e in [ev_energy_entity(conf), *self._hp_subtract_ids(conf)] if e]
                    ids = [*terms[0], *terms[1], *terms[2], *_as_list(terms[3]), *_as_list(terms[4]), *subtract]
                    try:
                        sums = await async_fetch_hourly_sums(
                            self.hass, ids,
                            dt_util.utc_from_timestamp(min(missing) - 3600),
                            dt_util.utc_from_timestamp(base + 3600),
                        )
                        for h in missing:
                            value = household_hour(sums, terms, subtract, h)
                            if value is not None:
                                self._usage_measured[h] = value
                    except Exception as err:  # noqa: BLE001 - no correction this time, never a failed cycle
                        _LOGGER.debug("ESS Manager: short-term usage correction not read: %s", err)
        measured = [self._usage_measured.get(h) for h in hours]
        forecast = [self._usage_seen.get(h) for h in hours]
        offset = short_term_offset(measured, forecast)
        out, added = apply_short_term(usage, offset)
        self._usage_short = {
            "offset_kwh_h": offset,
            "hours": [[h, f, m] for h, f, m in zip(hours, forecast, measured)],
            "added": added[:6],
        }
        return out, added

    async def _async_refresh_measured_today(self, conf: dict[str, Any], usage_source: Any, now: datetime) -> None:
        """Today's measured hours for the battery card (as of v0.5.1) - see
        usage_forecast.measured_hours. Read from the same statistics as the
        usage forecast, every 15 minutes (a just-ended hour's statistic lands
        a few minutes after the hour). Display only: a failure keeps the
        last result and never fails the update."""
        day_start = dt_util.start_of_local_day(now)
        if (
            self._measured_today_at is not None
            and self._measured_today is not None
            and self._measured_today["start"] == day_start
            and now - self._measured_today_at < timedelta(minutes=15)
        ):
            return
        if usage_source == USAGE_SOURCE_CONSUMPTION_SENSOR:
            terms = ([e for e in conf.get(CONF_USAGE_CONSUMPTION_ENTITIES, []) or [] if e], [], [], None, None)
        elif usage_source == USAGE_SOURCE_ENERGY_DASHBOARD and self._energy_dashboard_sources:
            src = self._energy_dashboard_sources
            terms = (src["import"], src["export"], src["solar"], src["battery_charge"], src["battery_discharge"])
        else:
            return
        if not terms[0]:
            return
        ids = [*terms[0], *terms[1], *terms[2], *(terms[3] or []), *(terms[4] or [])]
        self._measured_today_at = now
        try:
            hourly_sums = await async_fetch_hourly_sums(
                self.hass, ids, day_start - timedelta(hours=1), now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
            )
            hours = measured_hours(hourly_sums, *terms, day_start, now)
        except Exception as err:  # noqa: BLE001 - display only
            _LOGGER.debug("ESS Manager: could not read today's measured hours: %s", err)
            return
        self._measured_today = {"start": day_start, **hours}

    @staticmethod
    def _day_hours(day: date) -> list[int]:
        """The hour epochs of a local day (23 or 25 on a DST change)."""
        start = int(dt_util.start_of_local_day(day).timestamp())
        end = int(dt_util.start_of_local_day(day + timedelta(days=1)).timestamp())
        return list(range(start, end, 3600))

    def _usage_terms(self, conf: dict[str, Any], usage_source: Any) -> Optional[tuple]:
        """(import, export, solar, battery charge, battery discharge) for the
        household-usage identity, like the usage forecast."""
        if usage_source == USAGE_SOURCE_CONSUMPTION_SENSOR:
            ids = [e for e in conf.get(CONF_USAGE_CONSUMPTION_ENTITIES, []) or [] if e]
            return (ids, [], [], None, None) if ids else None
        if usage_source == USAGE_SOURCE_ENERGY_DASHBOARD and self._energy_dashboard_sources:
            src = self._energy_dashboard_sources
            if not src["import"]:
                return None
            return (src["import"], src["export"], src["solar"], src["battery_charge"], src["battery_discharge"])
        return None

    async def _async_forecast_check(self, conf: dict[str, Any], usage_source: Any, now: datetime) -> None:
        """Once a day (and an hour after a failed try): the forecast check
        from the statistics - see accuracy.py / accuracy_runtime.py.
        Display and buffer advice only: a failure keeps the last result."""
        today = now.date()
        today_iso = today.isoformat()
        if not self.acc.needs_refresh(today_iso, now.timestamp()):
            return
        # yesterday's last hour lands in the statistics a few minutes after midnight
        if self.acc.refreshed_day is not None and now.hour == 0 and now.minute < 20:
            return
        terms = self._usage_terms(conf, usage_source)
        if terms is None:
            return
        self.acc.tried_at = now.timestamp()
        try:
            solar_ids: list[str] = []
            try:
                solar_ids = list(energy_prefs_to_sources(await async_get_energy_prefs(self.hass)).get("solar") or [])
            except Exception:  # noqa: BLE001 - solar is optional here
                solar_ids = []
            ev_entity = ev_energy_entity(conf)
            hp_ids = self._hp_subtract_ids(conf)
            lookback = int(conf.get(CONF_USAGE_LOOKBACK_WEEKS, DEFAULT_USAGE_LOOKBACK_WEEKS))
            test_days = [
                ((today - timedelta(days=i)).isoformat(), self._day_hours(today - timedelta(days=i)))
                for i in range(accuracy.TEST_DAYS, 0, -1)
            ]
            today_start = dt_util.start_of_local_day(today)
            range_start = dt_util.start_of_local_day(today - timedelta(days=accuracy.TEST_DAYS)) - timedelta(
                weeks=lookback, hours=2
            )
            usage_ids = [*terms[0], *terms[1], *terms[2], *(terms[3] or []), *(terms[4] or [])]
            ids = list(dict.fromkeys([*usage_ids, *solar_ids, *([ev_entity] if ev_entity else []), *hp_ids]))
            sums = await async_fetch_hourly_sums(self.hass, ids, range_start, today_start + timedelta(hours=1))
            first = int(range_start.timestamp()) + 3600
            last = int(today_start.timestamp())
            ev_ids = [ev_entity] if ev_entity else []
            capacity = self.ctest.capacity(self.get_number(NUM_BATTERY_CAPACITY_KWH, 30.0))

            def _work() -> bool:
                # ~15 weeks of hours and a backtest: in a worker thread
                base = {e: accuracy.usage_hour(sums, terms, e, [*ev_ids, *hp_ids]) for e in range(first, last, 3600)}
                check_from = test_days[0][1][0]
                house = {e: accuracy.usage_hour(sums, terms, e, ev_ids) for e in range(check_from, last, 3600)}
                solar = (
                    {e: accuracy.sum_hour(sums, solar_ids, e) for e in range(check_from, last, 3600)} if solar_ids else None
                )
                self.acc.base_load = reserve.base_load(base, test_days)
                excluded = [k for k, on in (("heat_pump", bool(hp_ids)), ("ev", bool(ev_ids))) if on]
                return self.acc.refresh(
                    today_iso=today_iso,
                    today_start=last,
                    base_series=base,
                    house_series=house,
                    solar_series=solar,
                    test_days=test_days,
                    lookback_weeks=lookback,
                    capacity_kwh=capacity,
                    excluded=excluded,
                )

            changed = await self.hass.async_add_executor_job(_work)
        except Exception as err:  # noqa: BLE001 - display / advice only
            _LOGGER.warning("ESS Manager (%s): forecast check failed, trying again in an hour: %s", self.entry.title, err)
            return
        if changed:
            # the weights are in the cached usage forecast
            self._usage_forecast_cache = None
            self._usage_forecast_computed_at = None
        result = self.acc.result or {}
        _LOGGER.info(
            "ESS Manager (%s): forecast check - usage method %s (level %s, %s test days), buffer days %s",
            self.entry.title, self.acc.method, self.acc.level, (result.get("methods") or {}).get("test_days"),
            len(result.get("needed_pct") or []),
        )

    def _history_today(self, now: datetime, solar_points: list[dict]) -> Optional[dict[str, Any]]:
        """The Status sensor's history_today attribute (as of v0.5.1): today's
        complete hours since local midnight - measured household usage and
        solar production (the solar forecast for those hours when no solar
        statistic is known). None until the usage forecast has run today."""
        measured = self._measured_today
        day_start = dt_util.start_of_local_day(now)
        if not measured or measured["start"] != day_start:
            return None
        usage = measured["usage"]
        solar = measured["solar"]
        solar_measured = solar is not None
        if solar is None:
            solar = forecasting.build_solar_forecast(solar_points, day_start, len(usage))
        return {
            "start": day_start.isoformat(),
            "usage": usage,
            "solar": solar,
            "solar_measured": solar_measured,
        }

    async def _async_get_energy_dashboard_usage_forecast(self, conf: dict[str, Any], now: datetime) -> list[float]:
        """The h0..h120 usage forecast via the energy-balance identity
        (usage_forecast.compute_usage_forecast), with the grid/solar/battery
        statistics read live from Home Assistant's own Energy dashboard
        configuration (energy_source.py). Re-read on every recompute (not
        copied at setup), so an edit to the Energy dashboard is picked up
        automatically. Cached and recomputed once per hour; on a statistics
        error it falls back to the last good cache. What was actually
        detected is kept in self._energy_dashboard_sources and exposed on the
        Status sensor, so it can be checked against the Energy dashboard.
        """
        stale = self._usage_forecast_cache is None or usage_cache_is_stale(
            self._usage_forecast_computed_at, now
        )
        if not stale:
            return self._usage_forecast_cache

        prefs = await async_get_energy_prefs(self.hass)
        sources = energy_prefs_to_sources(prefs)
        self._energy_dashboard_sources = sources
        lookback_weeks = int(conf.get(CONF_USAGE_LOOKBACK_WEEKS, DEFAULT_USAGE_LOOKBACK_WEEKS))

        if not sources["import"]:
            # No grid import configured in the Energy dashboard (or it couldn't
            # be read at all) - there's no balance to compute. Keep the last
            # good forecast if there is one, otherwise zeros, rather than
            # failing the whole coordinator update.
            _LOGGER.warning(
                "ESS Manager: usage source is the Energy dashboard, but no grid import "
                "statistic was found there - configure the Energy dashboard's grid source"
            )
            if self._usage_forecast_cache is not None:
                return self._usage_forecast_cache
            self._set_usage_history([HISTORY_NONE] * FORECAST_HOURS, lookback_weeks)
            self._usage_missing = True
            return [0.0] * FORECAST_HOURS

        all_ids = [
            *sources["solar"],
            *sources["import"],
            *sources["export"],
            *sources["battery_charge"],
            *sources["battery_discharge"],
        ]
        base_hour = now.replace(minute=0, second=0, microsecond=0)
        range_start = base_hour - timedelta(weeks=lookback_weeks, hours=1)
        range_end = base_hour + timedelta(hours=1)
        ev_entity = ev_energy_entity(conf)
        if ev_entity:
            all_ids.append(ev_entity)
            range_start -= timedelta(days=1)  # whole local days for the car's sessions
        hp_ids = self._hp_subtract_ids(conf)
        all_ids.extend(hp_ids)

        try:
            hourly_sums = await async_fetch_hourly_sums(self.hass, all_ids, range_start, range_end)
        except Exception as err:  # noqa: BLE001 - a statistics/DB hiccup shouldn't fail the whole update
            _LOGGER.warning("ESS Manager: could not fetch usage-forecast statistics: %s", err)
            if self._usage_forecast_cache is not None:
                return self._usage_forecast_cache
            self._set_usage_history([HISTORY_NONE] * FORECAST_HOURS, lookback_weeks)
            self._usage_missing = True
            return [0.0] * FORECAST_HOURS

        self._usage_forecast_cache, hour_sources = compute_usage_forecast_detailed(
            hourly_sums,
            sources["import"],
            sources["export"],
            sources["solar"],
            sources["battery_charge"],
            sources["battery_discharge"],
            now,
            FORECAST_HOURS,
            lookback_weeks,
            subtract_entities=[*([ev_entity] if ev_entity else []), *hp_ids] or None,
            week_weights=self.acc.week_weights(lookback_weeks),
        )
        self._usage_hp_subtracted = bool(hp_ids)
        if ev_entity:
            self.ev.history = ev_hourly_history(
                hourly_sums,
                [ev_entity],
                (sources["import"], sources["export"], sources["solar"], sources["battery_charge"], sources["battery_discharge"]),
                sources["solar"],
                int(range_start.timestamp()),
                int(base_hour.timestamp()),
            )
        self._usage_forecast_computed_at = now
        self._usage_missing = False
        self._set_usage_history(hour_sources, lookback_weeks)
        return self._usage_forecast_cache

    async def _async_price_incl(self, conf: dict[str, Any], all_price: list[float], buy_price: list[float],
                                unit: int, now: datetime) -> dict[str, Any]:
        """Prices including taxes (as of 2026.10.44): with a supplier sensor
        one quarter is noted (once per quarter, minutes 5-12, so a sensor
        that changes a little late isn't caught on the old price); then the
        buy and sell prices incl per unit - None while there's no line (yet)."""
        mode = conf.get(CONF_PRICE_INCL_MODE) or pi.MODE_NONE
        attr: dict[str, Any] = {"mode": mode}
        if mode == pi.MODE_SENSOR:
            entity = conf.get(CONF_PRICE_INCL_ENTITY)
            if entity != self._price_incl_entity:
                self.price_model.reset()
                self._price_incl_entity = entity
            unit_ts = now.replace(minute=now.minute - now.minute % 15, second=0, microsecond=0).timestamp()
            state = self.hass.states.get(entity) if entity else None
            if (5 <= now.minute % 15 <= 12 and unit_ts > self._price_sampled_ts and state is not None
                    and 0 <= unit < len(all_price)):
                incl = pi.to_eur_per_kwh(_float_or(state.state, None), state.attributes.get("unit_of_measurement"))
                if incl is not None:
                    self.price_model.add(unit_ts, all_price[unit], incl)
                    self._price_sampled_ts = unit_ts
                    await self.price_store.async_save({**self.price_model.as_store(), "entity": entity})
            attr.update(self.price_model.attribute())
            attr["entity"] = entity
        line = pi.incl_line(mode, self.price_model.model, {
            "energy_tax": conf.get(CONF_PRICE_ENERGY_TAX), "purchase_fee": conf.get(CONF_PRICE_PURCHASE_FEE),
            "vat_percent": conf.get(CONF_PRICE_VAT_PERCENT, DEFAULT_PRICE_VAT_PERCENT)})
        if mode == pi.MODE_MANUAL:
            attr.update({"status": "ready", "a": round(line[0], 5), "b": round(line[1], 5)})
        self._buy_line = line or (1.0, 0.0)
        if line is None:
            return {"price_incl": attr if mode != pi.MODE_NONE else None, "all_buy_price_incl": None}
        return {"price_incl": attr, "all_buy_price_incl": pi.apply_line(buy_price, line)}

    def _update_price_forecast(self, conf: dict[str, Any], all_price: list[float], now: datetime) -> Optional[dict[str, Any]]:
        """The expected prices after the known ones (as of 2026.12.16), as
        the price sensor would give them; the buy prices of them for the
        plans in `_later_buy`. None without a price forecast."""
        self._later_buy = []
        mode = price_source.chosen(conf.get(CONF_PRICE_FORECAST), self.hass.config.country)
        main = mode == price_source.SOURCE_MAIN
        if mode == price_source.SOURCE_NONE:
            return None
        if len(self._prices["today"]) <= 25:   # (a price per hour: not supported)
            return None
        forecast = self.price_forecast
        self._maybe_fetch_price_forecast(now)
        midnight = dt_util.start_of_local_day()
        # the line only from the sensor's own prices, not from the reserve's
        sensor: list[Optional[float]] = []
        for key, source in (("today", self.price_cache.source), ("tomorrow", self.price_cache.tomorrow_source)):
            values = self._prices[key]
            if main:
                own = self._price_sensor.get(key) or []
                sensor += own if len(own) == len(values) else [None] * len(values)
            else:
                sensor += [None] * len(values) if source == "reserve" else values
        if forecast.update(forecast.table, all_price, int(midnight.timestamp()), now.timestamp(),
                           now.tzinfo, sensor, main):
            self.hass.async_create_task(self.price_forecast_store.async_save(forecast.as_store()))
        start = dt_util.as_local(dt_util.utc_from_timestamp(forecast.start))
        a, b = self._buy_line

        def buy_of(prices: list[Optional[float]]) -> list[Optional[float]]:
            return [None if p is None else round(a * p + b, 5) for p in self._savings_buy_of(prices, start)]

        self._later_buy = [float(p) for p in buy_of(forecast.price) if p is not None]
        # up to the end of the third day: what the price card shows
        end = dt_util.start_of_local_day(now.date() + timedelta(days=3)).timestamp()
        return forecast.attribute(buy_of, int((end - forecast.start) // pf.UNIT))

    def _maybe_measure_efficiency(self, conf: dict[str, Any], now: datetime) -> None:
        """Once a day, after noon: the inverter's efficiency of the days
        since the last time, in the background (as of 2026.12.24.4)."""
        ac_in, ac_out = list(conf.get(CONF_INVERTER_AC_IN_ENTITIES) or []), list(conf.get(CONF_INVERTER_AC_OUT_ENTITIES) or [])
        battery = conf.get(CONF_BATTERY_POWER_ENTITY)
        measured = self.inverter_efficiency
        if not ac_in or not battery:
            measured.use(None)
            return
        measured.use([ac_in, ac_out, battery, conf.get(CONF_BATTERY_POWER_SIGN) or "", "per_kw"], bool(conf.get(CONF_INVERTER_DC_SOLAR)))
        if wrong_unit(self.hass, [*ac_in, *ac_out, battery]):       # (2026.12.43) there's a notice of it
            return
        local = dt_util.as_local(now)
        noon = local.replace(hour=12, minute=0, second=0, microsecond=0)
        if local < noon + timedelta(minutes=10):        # the last 5 minutes have to be in the statistics
            noon = _noon_before(noon)
        if (min(measured.until, measured.battery_until) >= noon.timestamp() or now.timestamp() - self._efficiency_tried < 3600
                or (self._efficiency_task is not None and not self._efficiency_task.done())):
            return
        self._efficiency_tried = now.timestamp()
        self._efficiency_task = self.entry.async_create_background_task(
            self.hass, self._async_measure_efficiency(ac_in, ac_out, battery, conf, noon), f"{DOMAIN}_inverter_efficiency")

    async def _async_measure_efficiency(self, ac_in: list[str], ac_out: list[str], battery: str, conf: dict[str, Any],
                                        noon: datetime) -> None:
        """Day by day, so the main loop never has much to do at once."""
        measured, sources = self.inverter_efficiency, self.inverter_efficiency.sources
        sign = -1.0 if conf.get(CONF_BATTERY_POWER_SIGN) == BATTERY_POWER_DISCHARGE_POSITIVE else 1.0
        starts = [_noon_before(noon)]
        while len(starts) < max(recorder_keep_days(self.hass), 1) and starts[-1].timestamp() > measured.until:
            starts.append(_noon_before(starts[-1]))
        latitude, longitude = self.hass.config.latitude, self.hass.config.longitude
        try:
            for start in reversed(starts):
                end = _noon_before(start, -1)
                if end.timestamp() <= measured.until:
                    continue
                ids = [*ac_in, *ac_out, battery]
                stats = await async_fetch_5min_stats(self.hass, ids, start, end, ("mean",))
                series = {i: (stats.get(i) or {}).get("mean") or {} for i in ids}

                def work() -> dict[str, Any]:
                    return efficiency_night(
                        power_total([series[i] for i in ac_in]), power_total([series[i] for i in ac_out]) if ac_out else None,
                        {t: v * sign for t, v in series[battery].items()}, lambda t: _is_dark(latitude, longitude, t + 150))

                result = await self.hass.async_add_executor_job(work)
                if measured.sources != sources:         # Configure changed them meanwhile
                    return
                measured.missing = [i for i in ids if not series[i]]
                measured.add(int(start.timestamp()), int(end.timestamp()), result)
            await self._async_measure_battery(battery, sign, conf, noon)
            measured.error = None
        except Exception as err:  # noqa: BLE001 - only for the diagnostics; tried again within the hour
            measured.error = f"{type(err).__name__}: {err}"
            _LOGGER.debug("ESS Manager (%s): the inverter's efficiency couldn't be measured", self.entry.title, exc_info=True)
            return
        await self.async_persist_state()

    async def _async_measure_battery(self, battery: str, sign: float, conf: dict[str, Any], noon: datetime) -> None:
        """The battery's own round trip over the last BATTERY_DAYS, from the
        Energy dashboard's battery meters, checked with the shunt."""
        measured, sources = self.inverter_efficiency, self.inverter_efficiency.sources
        meters = energy_prefs_to_sources(await async_get_energy_prefs(self.hass))
        ids_in, ids_out = list(meters.get("battery_charge") or []), list(meters.get("battery_discharge") or [])
        soc_id = conf.get(CONF_BATTERY_SOC_ENTITY)
        if not ids_in or not ids_out:
            result: dict[str, Any] = {"reason": "no_meters"}
        else:
            end = noon.replace(hour=0)
            start = datetime.combine(end.date() - timedelta(days=BATTERY_DAYS), end.time(), end.tzinfo)
            days = await async_fetch_daily(self.hass, [*ids_in, *ids_out], [battery], start, end)
            charged = power_total([days.get(i) or {} for i in ids_in])
            discharged = power_total([days.get(i) or {} for i in ids_out])
            soc: list[Optional[float]] = [None, None]
            both = sorted(set(charged) & set(discharged))
            if both and soc_id:
                levels = (await async_fetch_hourly_means(
                    self.hass, [soc_id], dt_util.utc_from_timestamp(both[0]), end)).get(soc_id) or {}

                def midnight_after(t: int) -> int:
                    day = dt_util.as_local(dt_util.utc_from_timestamp(t))
                    return int(datetime.combine(day.date() + timedelta(days=1), day.time(), end.tzinfo).timestamp())

                known = await self.hass.async_add_executor_job(known_levels, {t: midnight_after(t) for t in both}, levels)
                if known:
                    first, last, *soc = known
                    charged, discharged = ({t: v for t, v in m.items() if first <= t <= last} for m in (charged, discharged))
            result = battery_round_trip(charged, discharged, {t: v * sign for t, v in (days.get(battery) or {}).items()},
                                        soc[0], soc[1], self.get_number(NUM_BATTERY_CAPACITY_KWH, 30.0))
        if measured.sources == sources:
            measured.take_battery(int(noon.timestamp()), result)

    def _efficiency_attr(self, conf: dict[str, Any]) -> Optional[dict[str, Any]]:
        """The measured efficiency next to the settings, for the settings screen."""
        card = self.inverter_efficiency.card()
        if card is None:
            return None
        curves = self._speed_curves(conf)
        night = conf.get(CONF_NIGHT_LIMIT_ENABLED)
        trials, unit = {}, units.price_unit(dt_util.now())
        for side, plan in (("charge", self._low_charge_plan), ("discharge", self._high_discharge_plan)):
            if (trial := pace.trial_now(plan, unit, or_next=True)) is not None:
                trials[side] = trial["kw"]
        return {**card, "set": [
            conf.get(CONF_CHARGE_EFFICIENCY_PERCENT, DEFAULT_CHARGE_EFFICIENCY_PERCENT),
            conf.get(CONF_DISCHARGE_EFFICIENCY_PERCENT, DEFAULT_DISCHARGE_EFFICIENCY_PERCENT)],
            "adopt": pace.adoptable(card), "speeds": {side: c.as_dict() for side, c in curves.items()}, "trials": trials, "to_max": self.try_to_max,
            "night": [float(conf.get(CONF_NIGHT_CHARGE_SPEED_KW, DEFAULT_NIGHT_CHARGE_SPEED_KW)),
                      float(conf.get(CONF_NIGHT_DISCHARGE_SPEED_KW, DEFAULT_NIGHT_DISCHARGE_SPEED_KW))] if night else None}

    def _speed_curves(self, conf: dict[str, Any]) -> dict[str, pace.Curve]:
        """Per side the measured loss up to the set speed (as of 2026.12.40)."""
        card = self.inverter_efficiency.card() or {}
        usable = not card.get("odd") and not card.get("missing")
        percent = (card.get("battery") or {}).get("percent")
        most = {"charge": float(conf.get(CONF_MAX_BATTERY_CHARGE_SPEED_KW, DEFAULT_MAX_BATTERY_CHARGE_SPEED_KW)),
                "discharge": float(conf.get(CONF_MAX_BATTERY_DISCHARGE_SPEED_KW, DEFAULT_MAX_BATTERY_DISCHARGE_SPEED_KW))}
        speed = {"charge": self.get_number(NUM_CHARGE_SPEED_KW, 7.0), "discharge": self.get_number(NUM_DISCHARGE_SPEED_KW, 10.0)}
        return {side: pace.Curve(side, card.get(side), min(most[side], speed[side]), percent, usable,
                                 most[side] if self.try_to_max else None) for side in pace.SIDES}

    async def async_adopt_efficiency(self) -> None:
        """The measured percentages into the settings (as of 2026.12.40)."""
        found = pace.adoptable(self.inverter_efficiency.card())
        if "charge" not in found:
            raise ValueError("The efficiency isn't measured well enough yet")
        self.hass.config_entries.async_update_entry(self.entry, options={
            **self.entry.options, CONF_CHARGE_EFFICIENCY_PERCENT: found["charge"],
            CONF_DISCHARGE_EFFICIENCY_PERCENT: found["discharge"]})

    def _with_trial(self, plan: dict[str, Any], side: str, curve: pace.Curve, now: datetime, cur_unit: int,
                    prices: list[float], night_kw: Optional[float], busy: set[int]) -> dict[str, Any]:
        """As a planned charge or sale starts: half an hour of it on each power
        that isn't measured yet, as many as suit (as of 2026.12.40). Looked at
        once per block, and not again within a day and a half of it. Up to
        the set speed, or the battery's highest when that's chosen."""
        if (trial := pace.trial_now(plan, cur_unit)) is not None:
            key = f"{side}:{trial['kw']:g}"
            self._tried_powers[key] = pace.tried(self._tried_powers.get(key), now.timestamp())
        if (not self.try_powers or "trials" in plan or not plan.get("active") or plan.get("target_reached")
                or not plan.get("start_unit", -1) <= cur_unit < plan.get("end_unit", -1)):
            return plan
        now_ts = now.timestamp()
        powers = [kw for kw in pace.missing_powers(curve) if pace.may_try(self._tried_powers.get(f"{side}:{kw:g}"), now_ts)]
        quarter = now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0).timestamp()
        latitude, longitude = self.hass.config.latitude, self.hass.config.longitude
        own = float(plan.get("battery_kw") or curve.full_kw)

        def dark(u: int) -> bool:
            at = quarter + (u - cur_unit) * 900
            return _is_dark(latitude, longitude, at) and _is_dark(latitude, longitude, at + 900)

        def within_night(kw: float, u: int) -> float:
            return forecasting.night_limit(kw, night_kw) if night_kw is not None and forecasting.unit_is_night(u, now) else kw

        found = pace.plan_trials(plan, side, powers, cur_unit + (1 if now.minute % 15 > 2 else 0),
                                lambda u: within_night(own, u), lambda u: within_night(curve.learn_kw, u), dark, prices, lambda u: u in busy, curve.efficiency(own) if curve.loss else 0.9) if powers else None
        if found is None:
            return {**plan, "trials": []}
        _LOGGER.info("ESS Manager (%s): half an hour of this %s at each of %s kW, to measure the efficiency there",
                     self.entry.title, side, ", ".join(f"{t['kw']:g}" for t in found["trials"]))
        return found

    def _maybe_fetch_price_forecast(self, now: datetime) -> None:
        """Fetch the price forecast in the background, when something new can
        be expected (as of 2026.12.21 - price_schedule.py; the last try is
        stored, so a restart changes nothing). Never holds up the planning."""
        forecast = self.price_forecast
        if self._price_forecast_task is not None and not self._price_forecast_task.done():
            return
        # its own start within the quarter, the same after a restart
        offset = zlib.crc32(self.entry.entry_id.encode()) % price_schedule.RETRY
        if not forecast.fetch_due(dt_util.as_local(now), bool(self._prices["today"]), offset):
            return
        forecast.fetched_at = now.timestamp()
        self._price_forecast_task = self.entry.async_create_background_task(
            self.hass, self._async_fetch_price_forecast(), f"{DOMAIN}_price_forecast")

    async def _async_fetch_price_forecast(self) -> None:
        """A failure keeps the last forecast, until it's too old."""
        forecast = self.price_forecast
        first = not forecast.table
        try:
            integration = await async_get_integration(self.hass, DOMAIN)
            table = await price_source.fetch(
                async_get_clientsession(self.hass), price_source.agent(integration.version, integration.documentation))
            forecast.take(table, dt_util.utcnow().timestamp(), dt_util.get_default_time_zone())
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            if forecast.error is None:
                _LOGGER.warning("The prices of %s couldn't be fetched or used (tried again within the hour): %s",
                                price_source.NAME, err or type(err).__name__)
            forecast.fetch_result(dt_util.utcnow().timestamp(), str(err) or type(err).__name__)
        else:
            forecast.fetch_result(dt_util.utcnow().timestamp(), None)
        await self.price_forecast_store.async_save(forecast.as_store())
        if first and forecast.table:
            await self.async_request_refresh()

    def _concept_error(self) -> None:
        """The draft plan failed: logged once, everything else goes on."""
        if not self._concept_failed:
            _LOGGER.exception("ESS Manager (%s): the draft plan after the known prices failed", self.entry.title)
        self._concept_failed = True

    def _concept_result(self, draft: Optional[dict[str, Any]], cur_unit: int, now: datetime,
                        known_units: int) -> Optional[dict[str, Any]]:
        """The draft plan for the cards, and noted next to the real plan."""
        if not self._later_buy:
            return None

        def at(unit: int) -> datetime:
            return units.shift(now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0),
                               timedelta(minutes=15 * (unit - cur_unit)))

        today = now.date()
        known = [d for d in (today + timedelta(days=k) for k in (1, 2)) if at(known_units - 1).date() >= d]
        real, _ = _planned_units(self._low_charge_plan)
        real.update(dict.fromkeys(plans.spike_charge_units(self._spike_plan, cur_unit), concept.CHARGE))
        real.update(dict.fromkeys(plans.full_charge_units(self._full_charge_plan, cur_unit), concept.CHARGE))
        # only days the draft covers to their end
        ahead = [d for d in (today + timedelta(days=k) for k in (1, 2))
                 if draft and d not in known and at(draft["end_unit"]).date() > d]
        if self.concept_log.note(today, draft and draft["planned"], ahead, real, known, at):
            self.concept_store.async_delay_save(self.concept_log.as_store, 300)
        if draft is None:
            return None
        return {
            "start": at(draft["start_unit"]).isoformat(), "stop": at(draft["end_unit"]).isoformat(),
            "blocks": concept.blocks(draft["planned"], draft["kwh"], draft["buy"], at),
            "battery_forecast": [round(v, 2) for v in draft["forecast"]],
        }

    def _later_price_limit(self, plan_buy: list[float], known_hours_left: float) -> Any:
        """What a charge for after the known prices may cost now: the estimate
        for the night after them (2026.12.5), and with a price forecast at
        most what it's expected to cost then (2026.12.16)."""
        night = price_reference.night_estimate(plan_buy, known_hours_left)
        if night is None or not self._later_buy:
            return night
        return pf.limit(self._later_buy, night)

    def _price_reference_now(self, now: datetime, hours_left: float,
                             hours_to_empty: Optional[int]) -> tuple[Optional[float], Optional[float], str]:
        """The reference price (buy price incl, as the plans use it) when it
        applies now, else None (as of 2026.11.50). From the day prices the
        savings keep (the last 14 days, also filled from the recorder).
        Also the reference itself and the reason before the fill hold
        (2026.11.66), for `_price_reference_after_plan`."""
        ref, days = self._price_reference_value(now)
        # with a price forecast: what buying after the known prices is
        # expected to cost, instead of what it cost last week (2026.12.16)
        expected = pf.cheap(self._later_buy)
        self._price_reference_expected = expected is not None
        ref = expected if expected is not None else ref
        raw = price_reference.active_reason(ref, hours_left, hours_to_empty)
        reason = price_reference.fill_reason(raw, self._price_ref_fill_until, now.timestamp())
        self._price_reference_days = days
        self._set_price_reference_attr(now, ref, reason)
        return (ref if reason == "active" else None), ref, raw

    def _set_price_reference_attr(self, now: datetime, ref: Optional[float], reason: str) -> None:
        until = self._price_ref_fill_until
        self._price_reference_attr = price_reference.attribute(
            ref, reason, self._price_reference_days, now.date(),
            dt_util.as_local(dt_util.utc_from_timestamp(until)).isoformat() if until is not None else None,
            self._price_reference_expected)

    def _price_reference_after_plan(self, now: datetime, ref: Optional[float], raw: str, used: Optional[float],
                                    plan: Optional[dict], cur_unit: int) -> bool:
        """Update the fill hold after the charge plan (2026.11.66). True when
        the hold ended this cycle while it kept the reference out - the plan
        is then made again with the reference."""
        blocks: list[tuple[float, float]] = []
        if plan and plan.get("active"):
            spans = plan.get("blocks") or ([plan] if plan.get("start_unit") is not None else [])
            for b in spans:
                try:
                    blocks.append((plans._unit_epoch(now, cur_unit, int(b["start_unit"])),
                                   plans._unit_epoch(now, cur_unit, int(b["end_unit"]))))
                except (KeyError, TypeError, ValueError):
                    continue
        was = self._price_ref_fill_until
        self._price_ref_fill_until = price_reference.next_fill_hold(raw, was, now.timestamp(), blocks)
        held = used is None and raw == "active" and ref is not None and was is not None
        if held and self._price_ref_fill_until is None:
            self._set_price_reference_attr(now, ref, "active")
            return True
        self._set_price_reference_attr(now, ref, price_reference.fill_reason(
            raw, self._price_ref_fill_until, now.timestamp()))
        return False

    def _price_reference_value(self, now: datetime) -> tuple[Optional[float], dict[str, Optional[float]]]:
        """The reference price of the last week and its day values, whether
        the battery's plans use it now or not - a car's "full by" after the
        known prices uses it too (as of 2026.11.57)."""
        today = now.date()
        days: dict[str, Optional[float]] = {}
        for day, prices in self.savings.prices.items():
            try:
                d = date.fromisoformat(day)
            except ValueError:
                continue
            if not (1 <= (today - d).days <= price_reference.LOOKBACK_DAYS):
                continue
            start = dt_util.start_of_local_day(d)
            buy = self._savings_buy_of(list(prices), start)
            a, b = self._buy_line
            days[day] = price_reference.day_value([None if p is None else a * p + b for p in buy])
        return price_reference.reference(days, today), days

    # -- what the battery saves (as of 2026.11.0) ------------------------------
    def _savings_buy_of(self, prices: list[Optional[float]], day_start: datetime) -> list[Optional[float]]:
        """A day's buy prices: price + transport (the tariff now), bare -
        the line incl taxes is put on when shown."""
        tariff = max(self.get_number(NUM_TRANSPORT_TARIFF, 0.0), 0.0)
        if not tariff or not self._transport_factors:
            return list(prices)
        times = transport.unit_local_times(day_start, len(prices), day_start.tzinfo)
        factors = transport.unit_factors(times, self._transport_factors)
        return [None if p is None else round(p + tariff * factors[i], 5) for i, p in enumerate(prices)]

    async def _async_savings_sources(self) -> Optional[dict[str, list[str]]]:
        if self._savings_sources is None or time.monotonic() - self._savings_sources_at > 3600:
            self._savings_sources = energy_prefs_to_sources(await async_get_energy_prefs(self.hass))
            self._savings_sources_at = time.monotonic()
        return self._savings_sources

    def _savings_start(self, conf: dict[str, Any], prices_today: list[float], now: datetime) -> None:
        """Start the savings work in the background when it's due: the
        finished days the recorder still has once a day (and at the start),
        today once a quarter. Never holds up or breaks the planning."""
        if self._savings_task is not None and not self._savings_task.done():
            return
        fill_due = self.savings.filled_for != now.date().isoformat() and now.hour * 60 + now.minute >= 15
        today_due = now.timestamp() - self.savings.today_at >= 900 and now.minute % 15 >= 2
        if not (fill_due or today_due):
            return
        self._savings_task = self.hass.async_create_background_task(
            self._async_savings(conf, list(prices_today), now, fill_due), f"{DOMAIN}_savings")

    async def _async_savings(self, conf: dict[str, Any], prices_today: list[float], now: datetime, fill: bool) -> None:
        try:
            sources = await self._async_savings_sources() or {}
            if not sources.get("import"):
                self.savings.status = "no_grid"
                return
            if not (sources.get("battery_charge") or sources.get("battery_discharge")):
                self.savings.status = "no_battery"
                return
            self.savings.status = "ok"
            fetch_stats = lambda ids, start, end: async_fetch_5min_changes(self.hass, ids, start, end)  # noqa: E731
            price_entity = conf.get(CONF_PRICE_ENTITY)
            main = conf.get(CONF_PRICE_FORECAST) == price_source.SOURCE_MAIN

            async def fetch_prices(start: datetime, end: datetime) -> list[tuple[float, float]]:
                if not price_entity:
                    return []
                rows = await async_fetch_numeric_states(self.hass, price_entity, start, end)
                if main and rows:   # as the prices the plans count with
                    values = self.price_forecast.bare([v for _, v in rows])
                    return list(zip([t for t, _ in rows], values)) if values else []
                return rows

            # (as of 2026.11.8) the battery's stock follows its state of charge
            soc_id = conf.get(CONF_BATTERY_SOC_ENTITY)
            capacity = self.get_number(NUM_BATTERY_CAPACITY_KWH, 30.0)

            async def fetch_soc(start: datetime, end: datetime) -> dict[int, float]:
                # no statistics for it (no state_class) or none to be had: no stock, the rest as before
                try:
                    return await async_fetch_5min_soc(self.hass, soc_id, start, end, capacity)
                except Exception as err:  # noqa: BLE001
                    _LOGGER.debug("ESS Manager (%s): no state of charge statistics for the savings: %s", self.entry.title, err)
                    return {}
            eff = (
                _efficiency(conf.get(CONF_CHARGE_EFFICIENCY_PERCENT, DEFAULT_CHARGE_EFFICIENCY_PERCENT)),
                _efficiency(conf.get(CONF_DISCHARGE_EFFICIENCY_PERCENT, DEFAULT_DISCHARGE_EFFICIENCY_PERCENT)),
            )
            if fill:
                keep = recorder_keep_days(self.hass)
                if await self.savings.async_fill(now, keep, sources, fetch_stats, fetch_prices, self._savings_buy_of,
                                                 fetch_soc, eff):
                    await self.savings_store.async_save(self.savings.as_store())
            await self.savings.async_today(now, sources, fetch_stats, prices_today, self._savings_buy_of, fetch_soc, eff)
        except Exception as err:  # noqa: BLE001 - the savings card must never stop the planning
            _LOGGER.warning("ESS Manager (%s): savings not worked out this time: %s", self.entry.title, err)
            self.savings.today_at = now.timestamp()
            self.savings.filled_for = now.date().isoformat() if fill else self.savings.filled_for

    async def _async_buy_prices(self, all_price: list[float]) -> tuple[float, list[float]]:
        """(tariff, buy prices) from the "Transport tariff" number entity
        (default 0 = no transport: the buy prices are the prices)."""
        tariff = max(self.get_number(NUM_TRANSPORT_TARIFF, 0.0), 0.0)
        if not tariff:
            return 0.0, list(all_price)
        if self._transport_factors is None:
            try:
                self._transport_factors = await self.hass.async_add_executor_job(transport.load_factors)
            except (OSError, ValueError) as err:
                # Shipped with the integration and unit-tested, so this
                # shouldn't happen - but never stop planning over it.
                _LOGGER.error("ESS Manager: could not read transport_factors.json (%s) - using factor 1.0", err)
                self._transport_factors = {month: [1.0] * 24 for month in range(1, 13)}
        times = transport.unit_local_times(dt_util.start_of_local_day(), len(all_price), dt_util.now().tzinfo)
        factors = transport.unit_factors(times, self._transport_factors)
        return tariff, transport.compute_buy_prices(all_price, tariff, factors)

    def _set_usage_history(self, hour_sources: list[str], lookback_weeks: int) -> None:
        """Store how the usage forecast was filled in, and log it once
        whenever the status changes (not every hour)."""
        history = summarize_usage_history(hour_sources, lookback_weeks)
        self._usage_history = history
        status = history["status"]
        if status == self._usage_history_logged_status:
            return
        if history["hours_without_history"]:
            _LOGGER.warning(
                "ESS Manager (%s): %s of the next %s hours have no household usage history yet and count "
                "as 0 kWh - usually a new statistic or sensor; this fills in as history builds up",
                self.entry.title,
                history["hours_without_history"],
                history["forecast_hours"],
            )
        elif history["hours_recent_days"]:
            _LOGGER.warning(
                "ESS Manager (%s): %s of the next %s hours have no same-weekday usage history yet and use "
                "the average of the last days instead - usually a statistic or sensor younger than a week",
                self.entry.title,
                history["hours_recent_days"],
                history["forecast_hours"],
            )
        elif self._usage_history_logged_status is not None:
            _LOGGER.info("ESS Manager (%s): usage forecast has full same-weekday history again", self.entry.title)
        self._usage_history_logged_status = status

    def _update_usage_history_issue(self) -> None:
        """Repairs notice while more than half of the forecast has no usage
        history at all; removed by itself once history is there."""
        issue_id = f"{USAGE_HISTORY_ISSUE}_{self.entry.entry_id}"
        if not self.usage_history_mostly_missing():
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        history = self._usage_history or {}
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=USAGE_HISTORY_ISSUE,
            translation_placeholders={
                "entry_title": self.entry.title,
                "hours": str(history.get("hours_without_history", 0)),
                "total": str(history.get("forecast_hours", 0)),
            },
            learn_more_url="https://github.com/MisterX-RC/ESS-manager-HA#household-usage-forecast",
        )

    @property
    def usage_history(self) -> Optional[dict[str, Any]]:
        return self._usage_history

    def usage_history_mostly_missing(self) -> bool:
        """More than half the forecast hours have no usage history at all
        (the Repairs notice condition)."""
        history = self._usage_history
        return bool(
            history
            and history["status"] == HISTORY_STATUS_NONE
            and history["hours_without_history"] * 2 > history["forecast_hours"]
        )

    def _get_voltage_diff(self, conf: dict[str, Any]) -> Optional[float]:
        """The cell voltage differential (millivolts) fed to the full-charge
        balancing plan, from whichever of the two configured sources
        applies - see const.py's CONF_VOLTAGE_DIFF_ENTITY docstring for the
        full reasoning. Which source is used is decided purely by which
        fields are configured (not by their live availability this cycle),
        so behavior doesn't flip between the two sources moment to moment:

        - Both CONF_LOW_CELL_VOLTAGE_ENTITY and CONF_HIGH_CELL_VOLTAGE_ENTITY
          set: derive it as (highest - lowest), converted from volts (how
          individual per-cell voltage sensors are conventionally reported in
          Home Assistant) to millivolts by multiplying by 1000, to match the
          millivolt convention the single-sensor path and
          plans.compute_full_charge_plan's balance_threshold default (10.0)
          already assume. If either reading is currently unavailable, the
          result is None for this cycle rather than falling back to some
          fixed voltage - compute_full_charge_plan already treats None as
          "assume not balanced yet" (its own 999.0 fallback), which is the
          correct, conservative behavior here too.
        - Otherwise, CONF_VOLTAGE_DIFF_ENTITY set: read it directly, assumed
          to already be in millivolts (this is how it worked before this
          option existed, e.g. a JK BMS's own "cell voltage differential"
          sensor - unchanged for anyone with this already configured).
        - Neither set: None (the full-charge plan just never ends its
          holding phase on voltage, only via its max-hold-minutes timeout).
        """
        low_entity = conf.get(CONF_LOW_CELL_VOLTAGE_ENTITY)
        high_entity = conf.get(CONF_HIGH_CELL_VOLTAGE_ENTITY)
        if low_entity and high_entity:
            low_v = _get_float_state(self.hass, low_entity, default=None)
            high_v = _get_float_state(self.hass, high_entity, default=None)
            return display.cell_voltage_differential_mv(low_v, high_v)

        voltage_diff_entity = conf.get(CONF_VOLTAGE_DIFF_ENTITY)
        if voltage_diff_entity:
            return _get_float_state(self.hass, voltage_diff_entity, default=999.0)
        return None

    # -- main update ----------------------------------------------------------
    async def _async_update_data(self) -> dict[str, Any]:
        """One cycle, timed (as of 2026.10.44): the last 60 cycles' duration
        is in the diagnostics - to see what a cycle costs on, say, a
        Raspberry Pi."""
        started = time.perf_counter()
        try:
            return await self._loop_cycle.run(self._async_update_data_inner())
        finally:
            self._cycle_ms.append(round((time.perf_counter() - started) * 1000.0, 1))
            del self._cycle_ms[:-60]

    def async_update_listeners(self) -> None:
        """The entities take over the cycle's outcome - on the main loop, timed."""
        started = time.perf_counter()
        try:
            super().async_update_listeners()
        finally:
            took = time.perf_counter() - started
            self._loop_entities.add(took, took)

    def loop_timing(self) -> dict[str, Any]:
        """How long the main loop was busy with it (ms) for the diagnostics
        (as of 2026.12.24.2): the last 60 cycles, updating the entities
        after them, and the fast loop's rounds."""
        return {
            "cycle": self._loop_cycle.as_dict(),
            "entities": self._loop_entities.as_dict(),
            "fast_loop": self._loop_fast.as_dict(),
        }

    def cycle_timing(self) -> Optional[dict[str, Any]]:
        """The last 60 cycles' duration (ms) for the diagnostics."""
        if not self._cycle_ms:
            return None
        ms = self._cycle_ms
        return {"last_ms": ms[-1], "avg_ms": round(sum(ms) / len(ms), 1), "max_ms": max(ms), "cycles": len(ms)}

    async def _async_update_data_inner(self) -> dict[str, Any]:
        # One cycle at a time: Home Assistant's coordinator runs every
        # refresh (the minute timer, the quarter boundary, a setting changed)
        # under one lock, so the plans in the worker thread never run twice
        # alongside each other (checked by a test, 2026.10.20).
        try:
            data = await self._async_compute()
        except Exception as err:
            # Fail-safe for direct control: never leave the last command
            # running while the integration can't see what's happening.
            # Does nothing unless direct control is on.
            await self.controller.async_idle(self.control_settings(), f"update failed: {err}")
            if self.ctest.running:      # nobody watches the cells meanwhile
                self.ctest._abort(dt_util.now(), "update_failed")
                self._fast = None
                await self._async_ctest_send()
            self._record_decision({"action": "idle (fail-safe)", "status": f"update failed: {err}"})
            self._report_control_problem(dt_util.now())
            self._report_cycle_problem(err)
            raise
        self._report_cycle_problem(None)
        return data

    def _report_cycle_problem(self, err: Optional[BaseException]) -> None:
        """A cycle that stopped on an unexpected error (as of 2026.11.65) -
        a bug, a recorder error, data it can't handle. The known reasons
        (a sensor without a value, waiting after the start, a removed usage
        source) are UpdateFailed and have a notice of their own (or need
        none), so they don't count."""
        active = err is not None and not isinstance(err, UpdateFailed)
        error = ""
        if active:
            frames = traceback.extract_tb(err.__traceback__)
            where = ""
            if frames:
                last = frames[-1]
                where = f" - in {os.path.basename(last.filename)} line {last.lineno} ({last.name})"
            error = f"{type(err).__name__}: {err}"[:240] + where
            # the diagnostics show where it happened (the last frames)
            self._last_traceback = [
                f"{os.path.basename(f.filename)}:{f.lineno} {f.name}: {(f.line or '').strip()[:160]}"
                for f in frames[-8:]
            ] + [f"{type(err).__name__}: {str(err)[:300]}"]
        elif err is None:
            self._last_traceback = None
        self.problems.report("update_failed", active, dt_util.now(), {"error": error})

    async def _async_compute(self) -> dict[str, Any]:
        if not self._restored:
            await self._async_restore()

        conf = {**self.entry.data, **self.entry.options}
        now = dt_util.now()

        battery_soc_entity = conf.get(CONF_BATTERY_SOC_ENTITY)
        battery_soc_state = self.hass.states.get(battery_soc_entity) if battery_soc_entity else None
        self._report_input_problem(conf, now)
        if battery_soc_state is None or battery_soc_state.state in ("unknown", "unavailable", None):
            raise UpdateFailed(f"Battery SOC entity {battery_soc_entity} is unavailable")
        try:
            soc_now_percent = float(battery_soc_state.state)
        except (TypeError, ValueError) as err:
            raise UpdateFailed(f"Battery SOC entity {battery_soc_entity} has a non-numeric state") from err
        # (as of 2026.12.25) counted from where the capacity test found the
        # battery empty - here once, everything after it works with that
        soc_raw_percent = soc_now_percent
        self.ctest.note_soc(soc_raw_percent, now)
        soc_now_percent = self.ctest.soc(soc_raw_percent)

        price_entity = conf.get(CONF_PRICE_ENTITY)
        # (2026.11.64) the lists _report_input_problem resolved: the sensor's,
        # or the stored ones while it has none (price_cache.py)
        if (self.hass.states.get(price_entity or "") is None and not self._prices["today"]
                and conf.get(CONF_PRICE_FORECAST) != price_source.SOURCE_MAIN):
            raise UpdateFailed(f"Price entity {price_entity} is unavailable")
        today_price = list(self._prices["today"])
        tomorrow_price = list(self._prices["tomorrow"])
        all_price = [float(p) for p in (today_price + tomorrow_price)]
        # Buying costs price + (transport tariff x factor) per unit; selling
        # is the plain price (as of v0.4.0 - see transport.py).
        transport_tariff, buy_price = await self._async_buy_prices(all_price)
        # Prices including taxes (as of 2026.10.44), counted as from 2027:
        # buying costs the price incl taxes (of price + transport), selling
        # brings in the bare price. Every plan uses these - also the negative
        # price threshold (on the buy price) and the spike margin (the real
        # gain per kWh).
        price_incl = await self._async_price_incl(conf, all_price, buy_price, units.price_unit(now), now)
        plan_buy = price_incl["all_buy_price_incl"] or buy_price
        plan_sell = all_price
        price_forecast_attr = self._update_price_forecast(conf, all_price, now)
        if self.savings.note_prices(now.date().isoformat(), [float(p) for p in today_price]):
            self.hass.async_create_task(self.savings_store.async_save(self.savings.as_store()))
        self._savings_start(conf, today_price and [float(p) for p in today_price] or [], now)

        # Only the two supported sources exist (v0.3.0). Anything else - an
        # entry still on a removed source that the v2 migration couldn't
        # switch automatically - stops planning with a clear error (and a
        # Repairs issue, see __init__.py) rather than planning with zero
        # household usage, which would schedule wildly wrong sales.
        usage_source = conf.get(CONF_USAGE_SOURCE)
        if usage_source == USAGE_SOURCE_CONSUMPTION_SENSOR:
            usage_forecast = await self._async_get_measured_usage_forecast(conf, now)
        elif usage_source == USAGE_SOURCE_ENERGY_DASHBOARD:
            usage_forecast = await self._async_get_energy_dashboard_usage_forecast(conf, now)
        else:
            raise UpdateFailed(
                f"Household usage source '{usage_source}' is no longer supported - choose the Energy "
                "dashboard or a consumption sensor in Configure (see Settings > Repairs)"
            )
        self._update_usage_history_issue()
        await self._async_refresh_measured_today(conf, usage_source, now)
        # The forecast check (as of 2026.10.22): once a day from the
        # statistics; the "pattern 6 weeks + level last week" method scales
        # the forecast when its backtest showed it's clearly better.
        await self._async_forecast_check(conf, usage_source, now)
        usage_factor = self.acc.usage_factor()
        if usage_factor != 1.0:
            usage_forecast = [round(u * usage_factor, 3) for u in usage_forecast]
        # the last three hours measured against their forecast (as of
        # 2026.11.33): the difference added to the coming hours, fading out
        usage_forecast, usage_short_added = await self._async_short_term(conf, usage_source, now, usage_forecast)

        solar_points: list[list[dict]] = []
        solar_attrs: list = []
        waiting_for: list[str] = []
        unreadable: list[str] = []
        for entity_id in conf.get(CONF_SOLAR_FORECAST_ENTITIES, []):
            state = self.hass.states.get(entity_id)
            if state is None or state.state in ("unavailable", "unknown"):
                waiting_for.append(entity_id)
            if state is not None:
                points = forecasting.solar_points_from_attributes(state.attributes)
                solar_points.append(points)
                solar_attrs.append(state.attributes)
                # Logged once per sensor (as of 2026.10.21): a sensor without a
                # known forecast attribute would otherwise count as no sun at all.
                # a known attribute that's empty for now (a Solcast day sensor
                # without data yet) is a format we read, just no sun in it
                known = "detailedHourly" in state.attributes or isinstance(state.attributes.get("forecast"), list)
                if not points and not known and state.state not in ("unavailable", "unknown"):
                    unreadable.append(entity_id)
                    if entity_id not in self._solar_format_warned:
                        self._solar_format_warned.add(entity_id)
                        _LOGGER.warning(
                            "ESS Manager (%s): %s has no solar forecast the integration can read "
                            "(a Solcast 'detailedHourly' or a Helios Forecast 'forecast' attribute) - "
                            "it counts as 0 kWh; check the solar forecast sensors in Configure",
                            self.entry.title, entity_id,
                        )
                elif points or known:
                    self._solar_format_warned.discard(entity_id)
        # (2026.11.65) also a sensor that's unavailable or gone after the
        # startup grace - planning goes on as if there's no sun from it
        if now - self._started_at >= STARTUP_GRACE:
            for entity_id in conf.get(CONF_SOLAR_FORECAST_ENTITIES, []):
                state = self.hass.states.get(entity_id)
                gone = state is None or state.state == "unavailable" or (
                    state.state == "unknown" and not forecasting.solar_points_from_attributes(state.attributes)
                    and not ("detailedHourly" in state.attributes or isinstance(state.attributes.get("forecast"), list)))
                if gone and entity_id not in unreadable:
                    unreadable.append(entity_id)
        self.problems.report("solar_unreadable", bool(unreadable), now, {"entities": ", ".join(unreadable)})
        if self._usage_missing:
            waiting_for.append("the household usage statistics")
        if waiting_for and now - self._started_at < STARTUP_GRACE:
            # see STARTUP_GRACE: no plans on half the data right after a start
            raise UpdateFailed(f"Just started - waiting for {', '.join(waiting_for)}")

        control_settings = ControlSettings(conf)
        if conf.get(CONF_GRID_SETPOINT_ENTITY):
            # A sensor, number or input_number (as of v0.3.4 - e.g. the
            # input_number an external automation writes), converted to W
            # from its own unit (kW input_numbers are common) and flipped
            # when its polarity is "positive = discharge".
            setpoint_state = self.hass.states.get(conf.get(CONF_GRID_SETPOINT_ENTITY))
            raw = _get_float_state(self.hass, conf.get(CONF_GRID_SETPOINT_ENTITY), default=0.0)
            unit = setpoint_state.attributes.get("unit_of_measurement") if setpoint_state else None
            setpoint_w = control.readback_to_watts(
                raw, unit, conf.get(CONF_GRID_SETPOINT_SIGN) or DEFAULT_GRID_SETPOINT_SIGN
            )
        else:
            # No separate readback sensor: with direct control, the target
            # number entity's own value is the best readback there is.
            readback = self.controller.readback_power_w(control_settings)
            setpoint_w = readback if readback is not None else 0.0
        # the car's grid window offset sent last cycle isn't the battery's
        # (as of 2026.10.27)
        setpoint_w -= self._ev_offset_w
        # With direct control, "idle" is whatever idle value is sent (e.g.
        # -30 W), so the Status's idle check uses that instead of 0 W.
        idle_setpoint_w = control_settings.idle_power_w if control_settings.active else IDLE_SETPOINT_W
        # while the setpoint follows the battery's power (the house from the
        # grid, solar export - as of 2026.10.41) the battery itself isn't
        # being charged or sold: for the Status that counts as idle
        if self._grid_use_kw is not None or self._export_kw is not None:
            setpoint_w = idle_setpoint_w
        # what was sent last, for the Status's "applied" check (as of
        # 2026.11.39) - without the car's offset, like the readback
        sent_w = self.controller.sent_power_w(control_settings)
        # (as of 2026.12.24.1) what came of it since: judged at the end of the cycle
        followed = self._follow_observation(conf, control_settings, sent_w)
        if sent_w is not None:
            sent_w -= self._ev_offset_w
        voltage_diff = self._get_voltage_diff(conf)
        # Third full-charge confirmation leg - the battery pack's own
        # measured voltage, checked against the adjustable target-voltage
        # number entity below (see compute_full_charge_plan's
        # voltage_at_target check). default=None (not 0.0) so a missing
        # reading is distinguishable from a genuine 0V reading.
        battery_voltage = _get_float_state(self.hass, conf.get(CONF_BATTERY_VOLTAGE_ENTITY), default=None)

        # -- tunables (numbers) ------------------------------------------------
        set_capacity_kwh = self.get_number(NUM_BATTERY_CAPACITY_KWH, 30.0)
        capacity_kwh = self.ctest.capacity(set_capacity_kwh)
        # Two minimum SOCs (as of v0.4.2): the solar-deficit one (the
        # original "Minimum SOC") and the solar-surplus one - which applies
        # is decided below, from the raw battery forecast.
        min_soc_deficit_percent = self.get_number(NUM_MIN_SOC_PERCENT, 15.0)
        surplus_entity = self._numbers.get(NUM_MIN_SOC_SURPLUS_PERCENT)
        if surplus_entity is not None:
            surplus_entity.seed_if_unset(min_soc_deficit_percent)
        min_soc_surplus_percent = self.get_number(NUM_MIN_SOC_SURPLUS_PERCENT, min_soc_deficit_percent)
        spike_min_entity = self._numbers.get(NUM_SPIKE_MIN_SOC_PERCENT)
        if spike_min_entity is not None:
            spike_min_entity.seed_if_unset(min_soc_deficit_percent)
        spike_min_soc_percent = self.get_number(NUM_SPIKE_MIN_SOC_PERCENT, min_soc_deficit_percent)
        max_soc_percent = self.get_number(NUM_MAX_SOC_PERCENT, 110.0)
        charge_speed_kw = self.get_number(NUM_CHARGE_SPEED_KW, 7.0)
        discharge_speed_kw = self.get_number(NUM_DISCHARGE_SPEED_KW, 10.0)
        # Not a `number` entity - a fixed hardware property set/edited via the
        # config/options flow, not a dashboard-adjustable setpoint.
        max_battery_charge_speed_kw = conf.get(CONF_MAX_BATTERY_CHARGE_SPEED_KW, DEFAULT_MAX_BATTERY_CHARGE_SPEED_KW)
        max_battery_discharge_speed_kw = conf.get(
            CONF_MAX_BATTERY_DISCHARGE_SPEED_KW, DEFAULT_MAX_BATTERY_DISCHARGE_SPEED_KW
        )
        # Inverter/battery efficiency (as of v0.4.3), also from the flow:
        # charged energy x efficiency reaches the battery, energy taken out
        # / efficiency leaves it - in the forecast and in every plan's
        # battery-side rates (the setpoints sent stay the grid-side speeds).
        charge_efficiency = _efficiency(conf.get(CONF_CHARGE_EFFICIENCY_PERCENT, DEFAULT_CHARGE_EFFICIENCY_PERCENT))
        discharge_efficiency = _efficiency(
            conf.get(CONF_DISCHARGE_EFFICIENCY_PERCENT, DEFAULT_DISCHARGE_EFFICIENCY_PERCENT)
        )
        # The house's own solar and usage (as of 2026.10.41): with the Energy
        # dashboard the usage is worked out from the grid, solar and battery
        # meters, so the losses are already in it - the forecast takes it as
        # it is. With a consumption sensor (the loads themselves) they're
        # added. A grid charge and a sale always count their losses.
        dashboard = conf.get(CONF_USAGE_SOURCE) == USAGE_SOURCE_ENERGY_DASHBOARD
        house_ce = 1.0 if dashboard else charge_efficiency
        house_de = 1.0 if dashboard else discharge_efficiency
        negative_price_charge_speed_kw = self.get_number(NUM_NEGATIVE_PRICE_CHARGE_SPEED_KW, charge_speed_kw * 2)
        spike_discharge_speed_kw = self.get_number(NUM_SPIKE_DISCHARGE_SPEED_KW, discharge_speed_kw * 1.5)
        negative_price_threshold = self.get_number(NUM_NEGATIVE_PRICE_THRESHOLD, -0.20)
        spike_margin = self.get_number(NUM_SPIKE_MARGIN, 0.40)
        minimum_charge_target_kwh = self.get_number(NUM_MINIMUM_CHARGE_TARGET_KWH, 5.0)
        # the shortest charge block, in quarters (as of 2026.10.6)
        min_charge_units = max(int(round(self.get_number(NUM_MINIMUM_CHARGE_MINUTES, 30.0) / 15)), 1)
        # The Safety buffer (as of 2026.10.22): the number entity, or - with
        # the "Automatic safety buffer" switch on and enough days measured -
        # the forecast check's advice, approached by at most 2 %-points a day.
        buffer_info = self.acc.buffer(
            self.get_number(NUM_SAFETY_BUFFER_PERCENT, 5.0), self.auto_buffer_on, now.date().isoformat()
        )
        safety_buffer_percent = buffer_info["effective"]
        planning_horizon_hours = int(self.get_number(NUM_PLANNING_HORIZON_HOURS, 72))
        full_charge_interval_days = self.get_number(NUM_FULL_CHARGE_INTERVAL_DAYS, 14.0)
        full_charge_max_hold_minutes = self.get_number(NUM_FULL_CHARGE_MAX_HOLD_MINUTES, 120.0)
        # Live-adjustable, unlike max_battery_charge/discharge_speed_kw above -
        # a calibration figure meant to be dialed in/tweaked from a dashboard,
        # not a fixed hardware property, so it's an ordinary `number` entity.
        full_charge_target_voltage = self.get_number(NUM_FULL_CHARGE_TARGET_VOLTAGE, DEFAULT_FULL_CHARGE_TARGET_VOLTAGE)

        # Kept on top of the low threshold when selling (see
        # compute_high_discharge_plan) - % of capacity, like min/max SOC.
        safety_buffer_kwh = round((safety_buffer_percent / 100) * capacity_kwh, 2)
        high_threshold_kwh = round((max_soc_percent / 100) * capacity_kwh, 2)
        upper_limit_kwh = capacity_kwh  # nominal 100% - the normal charge-target ceiling

        # -- forecasting pipeline ----------------------------------------------
        merged_solar_points = forecasting.merge_hourly_points(solar_points)
        solar_forecast = forecasting.build_solar_forecast(merged_solar_points, now, FORECAST_HOURS)
        solar_p90 = forecasting.solar_p90_forecast(solar_attrs, now, FORECAST_HOURS)
        net_energy = forecasting.build_net_energy(solar_forecast, usage_forecast)
        # The heat pump (as of 2026.10.16): with its own metering its energy
        # is left out of the usage history and added here from the model;
        # without, the model's weather difference is added to the usual
        # forecast.
        hp_attribute = None
        if hp_meter(conf):
            day_start = int(dt_util.start_of_local_day(now).timestamp())
            hour0 = int(now.replace(minute=0, second=0, microsecond=0).timestamp())
            per_day = len(today_price) or 24
            hp_prices = {
                "buy": heatpump_house.hourly_prices(plan_buy, per_day, day_start, hour0, 48),
                "sell": heatpump_house.hourly_prices(plan_sell, per_day, day_start, hour0, 48),
                "surplus": [max(v, 0.0) for v in net_energy[:48]],
            }
            hp_total, hp_attribute = await self._async_heat_pump(conf, now, merged_solar_points, hp_prices)
            if hp_total and any(hp_total):
                usage_forecast = [round(max(u + h, 0.0), 3) for u, h in zip(usage_forecast, hp_total)]
                net_energy = forecasting.build_net_energy(solar_forecast, usage_forecast)
        # The electric car (as of 2026.10.11): its sessions are added to the
        # household usage (whose history leaves the car out); a solar
        # session charges on what the solar forecast has left after the house.
        ev_attribute = None
        ev_total = None
        ev_victron = None
        ev_entities: dict[str, str] = {}
        ev_batt = {
            "level_kwh": round(capacity_kwh * soc_now_percent / 100, 3),
            "floor_kwh": max(round(capacity_kwh * min_soc_deficit_percent / 100, 3) + safety_buffer_kwh, self._reserve_peak_kwh),
            "capacity_kwh": capacity_kwh,
            "max_discharge_kw": max_battery_discharge_speed_kw,
            "losses": charge_efficiency * discharge_efficiency,
            # (as of 2026.11.22) the night limit on the battery: at night it gives the car at most this
            "night_max_discharge_kw": (
                float(conf.get(CONF_NIGHT_DISCHARGE_SPEED_KW, DEFAULT_NIGHT_DISCHARGE_SPEED_KW))
                if conf.get(CONF_NIGHT_LIMIT_ENABLED) and conf.get(CONF_BATTERY_POWER_ENTITY) else None),
        }
        if conf.get(CONF_EV_ENABLED) and conf.get(CONF_EV_CHARGER) == EV_CHARGER_VICTRON:
            ev_entities = self._victron_entities(conf.get(CONF_EV_VICTRON_DEVICE))
            ev_victron = self._victron_inputs(conf, ev_entities, now, plan_buy, ev_batt)
        elif conf.get(CONF_EV_ENABLED) and conf.get(CONF_EV_CHARGER) == EV_CHARGER_ZAPPI:
            # (as of 2026.11.21) a zappi: the same session handling, its own driving
            ev_entities = self._zappi_entities(conf.get(CONF_EV_ZAPPI_DEVICE))
            ev_victron = self._zappi_inputs(conf, ev_entities, now, plan_buy, ev_batt)
            ev_victron["power_entity"] = conf.get(CONF_EV_POWER_ENTITY)
        if ev_victron is not None:
            # (as of 2026.11.57) a "full by" after the known prices: the known
            # quarters only up to the reference price, see ev_charger.plan_full_by_ref
            ev_victron["price_ref"] = self._price_reference_value(now)[0]
            # with a price forecast: what is expected before the car has to be done (2026.12.16)
            ev_victron["price_later"] = list(self._later_buy)
        if conf.get(CONF_EV_ENABLED):
            ev_total, ev_attribute = self.ev.update(
                {
                    "phases": conf.get(CONF_EV_PHASES, DEFAULT_EV_PHASES),
                    "min_current": conf.get(CONF_EV_MIN_CURRENT, DEFAULT_EV_MIN_CURRENT),
                    "max_current": conf.get(CONF_EV_MAX_CURRENT, DEFAULT_EV_MAX_CURRENT),
                    "predict": conf.get(CONF_EV_PREDICT, DEFAULT_EV_PREDICT),
                    "cars": conf.get(CONF_EV_CARS) or [],
                },
                now,
                dt_util.get_default_time_zone(),
                int(conf.get(CONF_USAGE_LOOKBACK_WEEKS, DEFAULT_USAGE_LOOKBACK_WEEKS)),
                net_energy,
                _power_w(self.hass, conf.get(CONF_EV_POWER_ENTITY)),
                _state_in_unit(self.hass, conf.get(CONF_EV_ENERGY_ENTITY), ("Wh",), 0.001),
                EV_DAYS,
                victron=ev_victron,
                # without the Victron charger: the phones for the 09:00 question (as of 2026.10.37)
                notify=None if ev_victron is not None else self._ev_notify_ctx(conf),
            )
            # the car's grid windows (Victron charger) don't come out of the
            # house battery: the grid setpoint covers them
            ev_grid = (ev_attribute or {}).get("grid_120h") or [0.0] * len(ev_total)
            if ev_victron is None and self._ev_charge_until and self._ev_charge_until > now.timestamp():
                # without Victron (as of 2026.10.40): neither does the car's
                # energy during the battery's running charge
                ev_grid = forecasting.ev_in_window(ev_total, now, self._ev_charge_until)
            if any(ev_total):
                usage_forecast = [round(u + e - g, 3) for u, e, g in zip(usage_forecast, ev_total, ev_grid)]
                net_energy = forecasting.build_net_energy(solar_forecast, usage_forecast)
        # the forecast check's snapshot of today (once, at the day's first
        # cycle): solar and the house's usage without the car
        day_hours = self._day_hours(now.date())
        house_forecast = usage_forecast if not ev_total else [round(u - e, 3) for u, e in zip(usage_forecast, ev_total)]
        if any(usage_short_added):
            # the forecast check judges the pattern itself, without the short-term correction
            house_forecast = [round(h - (usage_short_added[i] if i < len(usage_short_added) else 0.0), 3)
                              for i, h in enumerate(house_forecast)]
        self.acc.snapshot(
            now.date().isoformat(), day_hours, int(now.replace(minute=0, second=0, microsecond=0).timestamp()),
            solar_forecast, house_forecast,
        )
        battery_now_kwh = round(capacity_kwh * (soc_now_percent / 100), 2)
        # The night limit on the battery (as of 2026.11.22): with the battery's
        # power measured, 22:00-07:00 the battery itself charges and gives at
        # most the night speeds - more than that comes from the grid, held by
        # the same loop as the house from the grid. Without a battery power
        # sensor it stays a limit on the grid setpoint (as before).
        night_on = bool(conf.get(CONF_NIGHT_LIMIT_ENABLED))
        night_battery = night_on and bool(conf.get(CONF_BATTERY_POWER_ENTITY))
        night_discharge_cap = (float(conf.get(CONF_NIGHT_DISCHARGE_SPEED_KW, DEFAULT_NIGHT_DISCHARGE_SPEED_KW))
                               if night_battery else None)
        # max_battery_charge_speed_kw/max_battery_discharge_speed_kw are the
        # battery's own physical power limit - distinct from
        # charge_speed_kw/discharge_speed_kw above, which are how fast the
        # planning engines deliberately charge/discharge *from the grid*.
        # Whatever solar or usage would otherwise push the battery faster
        # than it can physically go is assumed to flow to/from the grid
        # instead, not the battery - see forecasting.build_battery_forecast.
        battery_forecast = forecasting.build_battery_forecast(
            net_energy,
            battery_now_kwh,
            now,
            max_battery_charge_speed_kw,
            max_battery_discharge_speed_kw,
            charge_efficiency=house_ce,
            discharge_efficiency=house_de,
            night_max_discharge_kw=night_discharge_cap,
        )

        # Solar deficit or surplus (as of v0.4.2): does the raw forecast run
        # empty before solar fills the battery? That decides which minimum
        # SOC - and so the low threshold every plan uses - applies.
        # Between 0% and 100% all along: the mode stays what it was (as of
        # 2026.10.8 - also across a restart, see _async_restore).
        solar_mode = forecasting.compute_solar_mode(battery_forecast, capacity_kwh, self._last_solar_mode)
        min_soc_percent = (
            min_soc_deficit_percent
            if solar_mode["mode"] == forecasting.SOLAR_MODE_DEFICIT
            else min_soc_surplus_percent
        )
        solar_mode["min_soc_percent"] = min_soc_percent
        solar_mode["min_soc_deficit_percent"] = min_soc_deficit_percent
        solar_mode["min_soc_surplus_percent"] = min_soc_surplus_percent
        low_threshold_kwh = round((min_soc_percent / 100) * capacity_kwh, 2)
        # In deficit mode the surplus minimum stays the hard floor below the
        # (higher) deficit minimum: the band between them isn't urgent and is
        # only charged as far as it fits (as of v0.5.13; see
        # plans.compute_low_charge_plan's floor_kwh).
        deficit_floor_kwh = (
            round((min_soc_surplus_percent / 100) * capacity_kwh, 2)
            if solar_mode["mode"] == forecasting.SOLAR_MODE_DEFICIT and min_soc_surplus_percent < min_soc_deficit_percent
            else None
        )

        # The emergency reserve (as of 2026.12.14, reserve.py): per forecast
        # hour the hard floor for the charge plan and every sale. Below it
        # already: the house from the grid, refilled in the cheapest quarters
        # of the next 12 hours.
        reserve_hours = self.get_number(NUM_RESERVE_HOURS, float(DEFAULT_RESERVE_HOURS))
        base_load = self.acc.base_load or {}
        reserve_kwh, reserve_now_kwh, reserve_floors = reserve.floors(
            net_energy, now.minute, base_load.get("normal_kw"), reserve_hours, capacity_kwh, house_ce, house_de)
        self._reserve_refill = reserve.catch_up(battery_now_kwh, reserve_now_kwh, self._reserve_refill, now)
        reserve_plan = reserve.eased(
            reserve_floors, battery_now_kwh, self._reserve_refill, now, bool(conf.get(CONF_ENABLE_GRID_USE_PLAN)))
        self._reserve_peak_kwh = max(reserve_floors[:24], default=0.0)
        # what a sale leaves at least, per hour until the end of the known
        # prices (as of 2026.12.22; up to then the highest of those hours for
        # the spike and the negative price sale)
        reserve_sale = reserve_floors[: max(24, (len(all_price) - units.price_unit(now)) // 4 + 1)]
        # the charge plan's own low threshold and hard floor: in a deficit the
        # reserve can be above the minimum SOC (a small battery)
        low_plan_kwh, low_floor_kwh = low_threshold_kwh, deficit_floor_kwh
        if solar_mode["mode"] == forecasting.SOLAR_MODE_DEFICIT:
            reserve_top = max(reserve_plan[: planning_horizon_hours + 1], default=0.0)
            if reserve_top > low_threshold_kwh:
                low_plan_kwh = reserve_top
                low_floor_kwh = deficit_floor_kwh if deficit_floor_kwh is not None else low_threshold_kwh

        # real quarters since midnight (as of 2026.10.25): the price list has
        # 100 units the day summer time ends and 92 the day it starts
        current_price_unit = units.price_unit(now)
        # hours of known prices left (as of 2026.12.9): the reference price
        # and the wait for later prices depend on this, not on whether
        # tomorrow's prices are known - so the plan doesn't change at midnight
        known_hours_left = price_reference.known_hours_left(
            len(plan_buy), current_price_unit, now.minute, now.second)

        # What a grid charge really adds to the battery per quarter (as of
        # 2026.10.4): the battery's max charge speed minus the solar already
        # charging it, so the charge plans skip quarters the sun already fills
        # and make their windows long enough.
        rate_units = max(len(all_price), 192)
        # The night limit (as of 2026.10.18): 22:00-07:00 its own speeds
        # replace every other charge/discharge speed
        night_charge_kw = float(conf.get(CONF_NIGHT_CHARGE_SPEED_KW, DEFAULT_NIGHT_CHARGE_SPEED_KW)) if night_on else None
        night_discharge_kw = float(conf.get(CONF_NIGHT_DISCHARGE_SPEED_KW, DEFAULT_NIGHT_DISCHARGE_SPEED_KW)) if night_on else None
        # the sales' night speed as a grid setpoint (as of 2026.11.22, the limit
        # on the battery): what the battery may give minus what the house
        # takes at night (its usual night usage, the next 24 hours)
        night_sell_kw = night_discharge_kw
        if night_battery and night_discharge_kw is not None:
            night_use = [max(-float(net_energy[h] or 0.0), 0.0) for h in range(min(24, len(net_energy)))
                         if forecasting.is_night_hour((now + timedelta(hours=h)).hour)]
            house_night_kw = sum(night_use) / len(night_use) if night_use else 0.0
            night_sell_kw = max(night_discharge_kw * house_de - house_night_kw, 0.01)
        charge_rates = forecasting.grid_charge_rates(
            net_energy, now, charge_speed_kw, max_battery_charge_speed_kw, rate_units,
            charge_efficiency, discharge_efficiency, night_kw=night_charge_kw, house_efficiency=(house_ce, house_de),
            night_battery=night_battery,
        )
        # what the grid imports per quarter while charging (as of 2026.11.25):
        # at night with the night limit not the full charge speed
        charge_imports = forecasting.grid_charge_imports(
            charge_rates, now, charge_speed_kw, charge_efficiency, night_kw=night_charge_kw,
            night_battery=night_battery, net=net_energy, max_charge_kw=max_battery_charge_speed_kw,
            house_efficiency=(house_ce, house_de),
        )
        # the house from the grid at low prices (as of 2026.10.41): what the
        # battery would give the house per quarter - planned with the charges
        grid_use_rates = (
            forecasting.grid_use_rates(net_energy, now, rate_units, house_de, max_battery_discharge_speed_kw)
            if conf.get(CONF_ENABLE_GRID_USE_PLAN) else None
        )
        # the draft plan after the known prices goes to the end of the third day (2026.12.18)
        concept_units = int((dt_util.start_of_local_day(now.date() + timedelta(days=3))
                             - dt_util.start_of_local_day(now.date())).total_seconds() // 900)
        # made once a quarter, and when the prices, the forecast or a setting change
        concept_key = (now.date(), current_price_unit, len(plan_buy), len(self._later_buy), self.price_forecast.made,
                       self._replan_requested)
        negative_charge_rates = forecasting.grid_charge_rates(
            net_energy, now, negative_price_charge_speed_kw, max_battery_charge_speed_kw, rate_units,
            charge_efficiency, discharge_efficiency, night_kw=night_charge_kw, house_efficiency=(house_ce, house_de),
            night_battery=night_battery,
        )

        # -- full charge plan ("days since last full" tracking) -----------------
        # Computed early, before every other plan, for two reasons: (1) so
        # battery_forecast_adjusted below can reflect it (see v0.1.14), and
        # (2) so the high discharge plan (below) can be told not to sell
        # off a future solar peak this plan is relying on - see
        # relying_on_peak_unit and the suppress_high_discharge logic just
        # before compute_high_discharge_plan's call. It doesn't depend on
        # any other plan or on forecast_with_spike for anything, so
        # computing it first changes nothing about its own result.
        #
        # "Days since last full" is tracked one of two ways, per
        # CONF_FULL_CHARGE_TRACKING_SOURCE: either read directly from an
        # external sensor that already tracks it (e.g. a BMS's own entity,
        # which resets to 0 the moment it observes a genuine full charge),
        # or self-tracked internally from the last time this integration's
        # own compute_full_charge_plan reported balance_confirmed. A missing/
        # unavailable external sensor falls back to full_charge_interval_days
        # (i.e. "treat as due"), matching the same bootstrapping convention
        # as "never observed full yet" below.
        if conf.get(CONF_FULL_CHARGE_TRACKING_SOURCE, DEFAULT_FULL_CHARGE_TRACKING_SOURCE) == (
            FULL_CHARGE_TRACKING_EXTERNAL_SENSOR
        ):
            time_since_full_days = _get_float_state(
                self.hass, conf.get(CONF_DAYS_SINCE_FULL_CHARGE_ENTITY), default=full_charge_interval_days
            )
        elif self._last_full_reached is not None:
            time_since_full_days = (now - self._last_full_reached).total_seconds() / 86400
        else:
            # Never observed full and no install time recorded - only an
            # installation from before v0.2.13 that has never balanced (new
            # installations start the clock at setup, see _async_restore).
            # Treat as overdue so a calibration charge gets scheduled.
            time_since_full_days = full_charge_interval_days

        # A setting changed since the last cycle: check running windows
        # again (see request_replan). Taken here, cleared once the plans are
        # done, so a cycle that fails before this point doesn't lose it.
        replan_seen = self._replan_requested
        replan = replan_seen > 0
        if not self._started_logged:
            self._started_logged = True
            _LOGGER.info(
                "ESS Manager (%s): first plan with capacity %s kWh, min SOC %s%%, max SOC %s%%, charge speed %s kW, "
                "discharge speed %s kW", self.entry.title, capacity_kwh, min_soc_deficit_percent, max_soc_percent,
                charge_speed_kw, discharge_speed_kw,
            )
        if replan:
            _LOGGER.info("ESS Manager (%s): started or a setting changed - re-planning, running windows included", self.entry.title)
        # A switch between solar surplus and deficit changes the minimum SOC
        # every plan works with, so it re-plans running windows too (v0.5.13).
        if self._last_solar_mode is not None and solar_mode["mode"] != self._last_solar_mode:
            _LOGGER.info(
                "ESS Manager (%s): solar mode %s -> %s - re-planning, running windows included",
                self.entry.title, self._last_solar_mode, solar_mode["mode"],
            )
            replan = True
        self._last_solar_mode = solar_mode["mode"]

        # -- the plans --------------------------------------------------------------
        # As of 2026.10.20 worked out on a worker thread: pure Python, and on a
        # small machine (a Raspberry Pi) heavy enough to stall Home Assistant's
        # event loop - every other integration with it - for a moment each
        # cycle. It only reads the values gathered above and writes this
        # coordinator's own plan state; nothing else touches that meanwhile
        # (the cycle is awaited), and a setting changed meanwhile is counted
        # by _replan_requested, settled below on the event loop.
        ctest_busy = self.ctest.busy
        # (as of 2026.12.40) the slower speeds a charge or a sale may take - pace.py
        curves = self._speed_curves(conf) if conf.get(CONF_BATTERY_POWER_ENTITY) else {}
        slower = {side: curves[side].speeds() if side in curves and self.dynamic_speed[side] else [] for side in pace.SIDES}

        def _plans() -> dict[str, Any]:
            if conf.get(CONF_ENABLE_FULL_CHARGE_PLAN, False):
                # Passes high_threshold_kwh (the max-SOC-based overshoot
                # ceiling, ~110% by default) rather than upper_limit_kwh
                # (nominal 100%) - compute_full_charge_plan uses it both to
                # decide whether a forecasted future solar peak already
                # amounts to a real, sustained overshoot (long enough to
                # finish cell-balancing on its own) and, if not, as the
                # reference point for how much to buy. battery_forecast (the
                # raw, unadjusted solar/usage projection - no price-driven
                # charging baked in) is what it searches for that peak in.
                self._full_charge_plan = plans.compute_full_charge_plan(
                    self._full_charge_plan,
                    current_price_unit,
                    now,
                    full_charge_interval_days,
                    time_since_full_days,
                    soc_now_percent,
                    full_charge_max_hold_minutes,
                    voltage_diff,
                    battery_now_kwh,
                    high_threshold_kwh,
                    usage_forecast,
                    charge_speed_kw,
                    plan_sell,
                    battery_forecast,
                    battery_voltage,
                    full_charge_target_voltage,
                    buy_price=plan_buy,
                    charge_efficiency=charge_efficiency,
                    replan=replan,
                    charge_rates=charge_rates,
                    min_charge_units=min_charge_units,
                    # (as of 2026.12.8) it fills to 100 %, and waits for
                    # tomorrow's prices like the low charge plan's later part
                    full_target_kwh=upper_limit_kwh,
                    later_max=price_reference.night_estimate(plan_buy, known_hours_left),
                )
            else:
                self._full_charge_plan = {"active": False, "phase": None}

            # Situation 1 (passive confirmation) and the fix for the old
            # SOC-crossing race condition both come from the same change: the
            # "days since last full" clock now resets strictly AFTER
            # compute_full_charge_plan runs, and only when ITS OWN output says
            # all three legs (SOC, voltage differential, battery voltage) were
            # genuinely satisfied together - never on a bare SOC threshold
            # crossing computed independently beforehand.
            if self._full_charge_plan.get("balance_confirmed"):
                self._last_full_reached = now
            if conf.get(CONF_ENABLE_FULL_CHARGE_PLAN, False):
                self._log_balancing(now, soc_now_percent, battery_voltage, voltage_diff, full_charge_target_voltage)

            # The negative price and spike plans size their charges and sales on
            # the level the battery will really be at, so they get the forecast
            # clipped at 100% too (as of 2026.10.1): after a day that fills it,
            # the energy over the top is gone. The chain of composed forecasts
            # below (for the sale plan) stays unclipped.
            battery_forecast_clipped, _ = forecasting.clip_at_capacity(battery_forecast, battery_now_kwh, upper_limit_kwh)

            # -- negative price plan -------------------------------------------------
            if conf.get(CONF_ENABLE_NEGATIVE_PRICE_PLAN, True):
                self._negative_price_plan = forecasting.night_discharge_plan(lambda kw: plans.compute_negative_price_plan(
                    self._negative_price_plan,
                    current_price_unit,
                    now,
                    all_price,
                    negative_price_threshold,
                    battery_forecast_clipped,
                    kw,
                    negative_price_charge_speed_kw,
                    # what's sold before it leaves the emergency reserve (as of 2026.12.14)
                    # per hour (as of 2026.12.22)
                    low_threshold_kwh,
                    # the most it can charge to: max SOC, but never above 100% -
                    # the battery can't hold more (as of 2026.10.1; up to then a
                    # max SOC of 110% let it plan 10% that can't go in)
                    min(high_threshold_kwh, upper_limit_kwh),
                    buy_price=plan_buy,
                    charge_efficiency=charge_efficiency,
                    discharge_efficiency=discharge_efficiency,
                    replan=replan,
                    charge_rates=negative_charge_rates,
                    max_discharge_kw=max_battery_discharge_speed_kw,
                    usage=usage_forecast,
                    floor_by_hour=reserve_sale,
                ), discharge_speed_kw, night_sell_kw, now=now)
            else:
                self._negative_price_plan = {"active": False}

            forecast_with_negative_price = plans.compose_forecast_with_negative_price(
                battery_forecast, self._negative_price_plan, current_price_unit, now, high_threshold_kwh - 0.01
            )

            # -- spike plan ------------------------------------------------------
            if conf.get(CONF_ENABLE_SPIKE_PLAN, True):
                self._spike_plan = forecasting.night_discharge_plan(lambda kw: plans.compute_spike_plan(
                    self._spike_plan,
                    current_price_unit,
                    all_price,
                    battery_forecast_clipped,
                    usage_forecast,
                    low_threshold_kwh,
                    upper_limit_kwh,
                    high_threshold_kwh,
                    spike_margin,
                    charge_speed_kw,
                    kw,
                    self._negative_price_plan,
                    minimum_charge_target_kwh,
                    buy_price=plan_buy,
                    charge_efficiency=charge_efficiency,
                    discharge_efficiency=discharge_efficiency,
                    replan=replan,
                    charge_rates=charge_rates,
                    today_units=len(today_price) or 96,
                    max_discharge_kw=max_battery_discharge_speed_kw,
                    charge_imports=charge_imports,
                    # the Spike minimum SOC, never under the low charge
                    # plan's own floor, plus the safety buffer like any sale -
                    # the automatic one (as of 2026.12.8) instead as a margin
                    # on the house's use until buying back pays: it measures how
                    # far the usage forecast is off, not a reserve to keep
                    # (the emergency reserve, as of 2026.12.14, is a reserve of its
                    # own: the buffer doesn't come on top of it)
                    spike_floor_kwh=round(
                        max((spike_min_soc_percent / 100) * capacity_kwh,
                            deficit_floor_kwh if deficit_floor_kwh is not None else low_threshold_kwh)
                        + (0.0 if buffer_info.get("auto_active") else safety_buffer_kwh), 2),
                    floor_by_hour=reserve_sale,
                    usage_margin_frac=(safety_buffer_percent / 100) if buffer_info.get("auto_active") else 0.0,
                    min_block_units=min_charge_units,
                ), spike_discharge_speed_kw, night_sell_kw, now=now)
            else:
                self._spike_plan = {"active": False}

            prev_low_plan = self._low_charge_plan
            # A spike sale the low charge plan would have to buy back before
            # it at a price where selling doesn't pay is dropped and the
            # plans worked out once more without it (as of 2026.12.1).
            fill_until_before = self._price_ref_fill_until
            for _spike_pass in range(2):
                forecast_with_spike = plans.compose_forecast_with_spike(
                    forecast_with_negative_price, self._spike_plan, current_price_unit, now, high_threshold_kwh - 0.01
                )

                # -- low charge / high discharge plans -----------------------------------
                # The charge plan works with the forecast clipped at 100% (as of
                # 2026.10.1): energy over the top goes to the grid, so after a day that
                # fills the battery the next dip starts from 100%, not from the running
                # sum. How much still fits is measured against the unclipped peak; the
                # sale plan below keeps the unclipped forecast (its highest point is
                # what it sells off).
                # With a full charge scheduled or charging (as of 2026.10.33) the low
                # charge plan works from the forecast with its quarters in it, and
                # can't use those quarters itself (the battery charges once), so it
                # only buys what the full charge doesn't bring in in time.
                forecast_for_low = plans.with_full_charge(forecast_with_spike, self._full_charge_plan, current_price_unit, now)
                full_quarters = plans.full_charge_units(self._full_charge_plan, current_price_unit)
                low_charge_rates = (
                    [0.0 if u in full_quarters else r for u, r in enumerate(charge_rates)]
                    if charge_rates is not None and full_quarters else charge_rates
                )
                # nor the spike plan's charge quarters (as of 2026.12.6), for a
                # charge or the house from the grid: since the spike window
                # leaves out dear edges it can stop short of full, and the low
                # charge plan then picked the same night quarters for the rest -
                # a charge the battery can't take twice. Their prices still
                # count for its limits.
                spike_quarters = plans.spike_charge_units(self._spike_plan, current_price_unit)
                forecast_with_spike_clipped, _ = forecasting.clip_at_capacity(forecast_for_low, battery_now_kwh, upper_limit_kwh)
                horizon_peak_kwh = max(forecast_for_low[0 : planning_horizon_hours + 1] or [battery_now_kwh])
                # the reference price of the last week (as of 2026.11.50): while
                # more than 6 hours of known prices are left, see price_reference.py
                ref_price, ref_value, ref_raw = self._price_reference_now(
                    now, known_hours_left,
                    price_reference.hours_below(forecast_for_low[0 : planning_horizon_hours + 1], low_threshold_kwh))

                # (as of 2026.12.40) the same charge at a slower speed: what it
                # loses less against the dearer quarters it takes. A running
                # block keeps the speed it started with.
                charge_options: dict[Optional[float], tuple] = {None: (charge_efficiency, low_charge_rates, charge_imports)}
                if slower["charge"] and charge_rates is not None:
                    for option in (None, *slower["charge"]):
                        kw = option or curves["charge"].full_kw
                        by_day = curves["charge"].efficiency(kw)
                        by_night = (curves["charge"].efficiency(forecasting.night_limit(kw, night_charge_kw))
                                    if night_charge_kw else None)
                        most = max_battery_charge_speed_kw if option is None else min(option, max_battery_charge_speed_kw)
                        rates = forecasting.grid_charge_rates(
                            net_energy, now, charge_speed_kw, most, rate_units, by_day, discharge_efficiency,
                            night_kw=night_charge_kw, house_efficiency=(house_ce, house_de), night_battery=night_battery,
                            night_efficiency=by_night)
                        imports = forecasting.grid_charge_imports(
                            rates, now, charge_speed_kw, by_day, night_kw=night_charge_kw, night_battery=night_battery,
                            net=net_energy, max_charge_kw=most, house_efficiency=(house_ce, house_de), night_efficiency=by_night)
                        charge_options[option] = (
                            by_day, [0.0 if u in full_quarters else r for u, r in enumerate(rates)], imports)

                def _low_plan(price_ref: Optional[float]) -> dict:
                    if len(charge_options) == 1:
                        return _low_plan_at(price_ref, None)
                    was = prev_low_plan or {}
                    if (not replan and was.get("active")
                            and was.get("start_unit", -1) <= current_price_unit < was.get("end_unit", -1)):
                        return _low_plan_at(price_ref, None)        # it's kept as it is
                    made = {kw: _low_plan_at(price_ref, kw) for kw in charge_options}
                    costs = [pace.charge_cost(p, charge_options[kw][2], plan_buy, discharge_efficiency) for kw, p in made.items()]
                    best = pace.pick_charge(costs[0], costs[1:])
                    if best is None:
                        return made[None]
                    kw = slower["charge"][best]
                    return {**made[kw], "battery_kw": kw}

                def _low_plan_at(price_ref: Optional[float], kw: Optional[float]) -> dict:
                    option_ce, option_rates, option_imports = charge_options[kw]
                    return plans.compute_low_charge_plan(
                        prev_low_plan,
                        current_price_unit,
                        forecast_with_spike_clipped,
                        now,
                        charge_speed_kw,
                        low_plan_kwh,
                        minimum_charge_target_kwh,
                        upper_limit_kwh,
                        usage_forecast,
                        plan_sell,
                        planning_horizon_hours,
                        battery_now_kwh,
                        high_threshold_kwh=high_threshold_kwh,
                        buy_price=plan_buy,
                        charge_efficiency=option_ce,
                        discharge_efficiency=discharge_efficiency,
                        replan=replan,
                        floor_kwh=low_floor_kwh,
                        floor_by_hour=reserve_plan,
                        peak_kwh=horizon_peak_kwh,
                        charge_rates=option_rates,
                        # (the full charge's own quarters too, as of 2026.12.8: not
                        # for the house from the grid either - it charges there)
                        blocked_units=(spike_quarters | set(full_quarters)) or None,
                        # a full charge counts as a charge between a quarter from
                        # the grid and the full battery (as of 2026.12.8)
                        spare_units=full_quarters or None,
                        # charge up to the low threshold plus the same Safety buffer a
                        # sale keeps (as of 2026.10.4)
                        charge_buffer_kwh=safety_buffer_kwh,
                        min_charge_units=min_charge_units,
                        hold_rates=grid_use_rates,
                        hold_factor=discharge_efficiency,
                        charge_imports=option_imports,
                        # cheap quarters from the grid on price alone with a deficit (2026.11.40)
                        deficit=solar_mode["mode"] == forecasting.SOLAR_MODE_DEFICIT,
                        # the high side of the solar forecast for a block's stop
                        # level (2026.11.47)
                        sun_extra=forecasting.solar_extra_p90(solar_p90, solar_forecast),
                        price_ref=price_ref,
                        later_max=later_max,
                    )

                # what's needed after the known prices only below the estimate
                # for the night after them (2026.12.5)
                # - with a price forecast below what it is expected to cost then
                later_max = self._later_price_limit(plan_buy, known_hours_left)
                self._low_charge_plan = _low_plan(ref_price)
                # a charge planned while the battery was about to run low is
                # finished without the reference (2026.11.66); once that hold
                # ends, the plan is made again with it
                if self._price_reference_after_plan(now, ref_value, ref_raw, ref_price,
                                                    self._low_charge_plan, current_price_unit):
                    self._low_charge_plan = _low_plan(ref_value)
                # a quarter that started with the house from the grid is finished that way (2026.11.30)
                if grid_use_rates is not None and not replan:
                    self._low_charge_plan = plans.keep_grid_use_quarter(prev_low_plan, self._low_charge_plan, current_price_unit)
                if _spike_pass == 0 and plans.spike_sale_bought_back_dear(
                        self._spike_plan, self._low_charge_plan, plan_buy, current_price_unit,
                        charge_efficiency * discharge_efficiency, spike_margin):
                    self._spike_plan = plans.without_spike_sale(self._spike_plan)
                    # the first pass's fill hold isn't kept (it was made for the sale)
                    self._price_ref_fill_until = fill_until_before
                    continue
                break
            # A full charge relying on a future solar peak (either genuinely
            # scheduled to buy up to it, or silently skipped because that peak
            # already reaches high_threshold_kwh on its own - see
            # relying_on_peak_unit in compute_full_charge_plan) needs that peak
            # left alone until it happens: compute_high_discharge_plan's own
            # peak-scan only looks planning_horizon_hours ahead and has no idea
            # the full-charge plan exists, so without this it could sell off
            # exactly the surplus energy the full-charge plan is counting on to
            # reach that peak for free. Also suppressed outright while a full
            # charge is actively charging or holding, since discharging then
            # would directly fight the charge/hold setpoint. Only blocks
            # scheduling a *new* discharge window - one already in progress
            # (locked in via compute_high_discharge_plan's own prev check)
            # finishes normally regardless.
            # (as of 2026.10.33 also while it's only scheduled: now that it no
            # longer holds the other plans back, a sale of the surplus would
            # only have to be bought back for it)
            full_charging_or_holding = self._full_charge_plan.get("active") and self._full_charge_plan.get("phase") in (
                "scheduled",
                "charging",
                "holding",
            )
            full_relying_on_peak_unit = self._full_charge_plan.get("relying_on_peak_unit")
            full_peak_not_yet_reached = full_relying_on_peak_unit is not None and current_price_unit < full_relying_on_peak_unit
            suppress_high_discharge = bool(full_charging_or_holding or full_peak_not_yet_reached)

            taken = plans.spike_charge_units(self._spike_plan, current_price_unit) | set(
                plans.full_charge_units(self._full_charge_plan, current_price_unit))
            if "charge" in curves:
                self._low_charge_plan = self._with_trial(
                    self._low_charge_plan, "charge", curves["charge"], now, current_price_unit, plan_buy, night_charge_kw, taken)

            prev_high_plan = self._high_discharge_plan

            def sale_at(speed_kw: float) -> dict[str, Any]:
                return forecasting.night_discharge_plan(lambda kw: plans.compute_high_discharge_plan(
                    prev_high_plan,
                    current_price_unit,
                    forecast_with_spike,
                    now,
                    kw,
                    high_threshold_kwh,
                    low_threshold_kwh,
                    usage_forecast,
                    plan_sell,
                    planning_horizon_hours,
                    battery_now_kwh,
                    suppress_high_discharge,
                    floor_by_hour=reserve_floors,
                    safety_buffer_kwh=safety_buffer_kwh,
                    # A sale triggered by the max-SOC threshold brings the peak down
                    # to 100% (as of v0.3.2), not to just under the threshold.
                    sale_target_kwh=upper_limit_kwh,
                    discharge_efficiency=discharge_efficiency,
                    replan=replan,
                    # a sale before an overflow has to beat the overflow's own price
                    # (as of 2026.10.10)
                    capacity_kwh=upper_limit_kwh,
                    # sales in blocks too, no shorter than a charge block (2026.10.10)
                    min_sale_units=min_charge_units,
                    max_discharge_kw=max_battery_discharge_speed_kw,
                ), speed_kw, night_sell_kw, now=now)

            self._high_discharge_plan = sale_at(discharge_speed_kw)
            sale = self._high_discharge_plan
            sale_running = bool(prev_high_plan) and not replan and prev_high_plan.get("active") and (
                prev_high_plan.get("start_unit", -1) <= current_price_unit < prev_high_plan.get("end_unit", -1))
            if slower["discharge"] and sale.get("active") and not sale_running:
                # (as of 2026.12.40) the same sale with the battery giving less:
                # the house's part comes first, the rest goes to the grid
                curve = curves["discharge"]
                house_kw = sum(max(-float(n or 0.0), 0.0) for n in net_energy[:24]) / max(len(net_energy[:24]), 1)
                options = []
                for kw in slower["discharge"]:
                    grid_kw = kw * discharge_efficiency - house_kw
                    if grid_kw >= 0.3:
                        found = sale_at(min(grid_kw, discharge_speed_kw))
                        options.append((kw, found, pace.sale_value(found, plan_sell, curve.efficiency(kw, house_kw))))
                full_kw = min(discharge_speed_kw + house_kw, max_battery_discharge_speed_kw)
                best = pace.pick_sale(sale, pace.sale_value(sale, plan_sell, curve.efficiency(full_kw, house_kw)),
                                      [(p, v) for _, p, v in options])
                if best is not None:
                    self._high_discharge_plan = {**options[best][1], "battery_kw": options[best][0]}
            if "discharge" in curves:
                self._high_discharge_plan = self._with_trial(
                    self._high_discharge_plan, "discharge", curves["discharge"], now, current_price_unit, plan_sell,
                    night_discharge_kw, taken)
            if ctest_busy:
                # (as of 2026.12.25) the capacity test, and the sun filling the
                # battery after it: no other plan buys or sells meanwhile
                self._full_charge_plan = {"active": False, "phase": None}
                self._spike_plan = {"active": False}
                self._low_charge_plan = {"active": False, "breach_unit": 999999}
                self._high_discharge_plan = {"active": False, "breach_unit": 999999}

            battery_forecast_adjusted_uncapped = plans.compose_forecast_adjusted(
                forecast_with_spike,
                self._low_charge_plan,
                self._high_discharge_plan,
                current_price_unit,
                now,
                full=self._full_charge_plan,
                upper_limit_kwh=upper_limit_kwh,
                battery_now_kwh=battery_now_kwh,
            )
            # What the battery will really hold (never above 100%) - shown on the
            # cards - and the solar surplus: hours the battery is full or can't
            # take all the solar, so it goes to the grid (as of 2026.10.1).
            battery_forecast_adjusted, spill_full = forecasting.clip_at_capacity(
                battery_forecast_adjusted_uncapped, battery_now_kwh, upper_limit_kwh
            )
            eff = house_ce if house_ce > 0 else 1.0
            solar_surplus = forecasting.solar_surplus_windows(
                [v / eff for v in spill_full],
                forecasting.rate_spill(net_energy, now, max_battery_charge_speed_kw, house_ce),
                now,
            )

            # For "Solar export" (as of 2026.11.3): the last quarter of the hour
            # the sun alone - the forecast without any plan - takes the battery
            # over the max SOC (the level that triggers a sale), and whether
            # there's solar left over right now. Not when only a grid charge
            # (or anything else) fills it: ESS Manager buys and sells as little
            # as it can, only the spike and negative price plans trade.
            hour0_unit = current_price_unit - (now.minute // 15)
            full_hour = next(
                (h for h, v in enumerate(battery_forecast) if v >= high_threshold_kwh - 0.01), None
            )
            full_unit = hour0_unit + full_hour * 4 + 3 if full_hour is not None else None
            # where solar export is expected (as of 2026.10.41, for the charts)
            export_expected = display.unit_windows(
                plans.solar_export_units(net_energy, current_price_unit, now, full_unit, plan_sell,
                                         today_units=len(today_price) or 96,
                                         neg=self._negative_price_plan),
                {}, current_price_unit, now,
            ) if conf.get(CONF_BATTERY_POWER_ENTITY) else []
            system_status, control_action = plans.compute_system_status_and_action(
                setpoint_w,
                idle_setpoint_w,
                current_price_unit,
                self._full_charge_plan,
                self._negative_price_plan,
                self._spike_plan,
                self._low_charge_plan,
                self._high_discharge_plan,
                battery_now_kwh,
                low_threshold_kwh,
                charge_speed_kw,
                discharge_speed_kw,
                plan_sell,
                full_unit=full_unit,
                solar_surplus_now=bool(net_energy) and net_energy[0] > 0,
                solar_export=bool(conf.get(CONF_BATTERY_POWER_ENTITY)),
                today_units=len(today_price) or 96,
                sent_w=sent_w,
            )
            # A charge to full followed straight by the house from the grid
            # (as of 2026.12.2): that stretch holds the battery full with the
            # charge setpoint on, so the cells balance for free - the
            # balancing is confirmed (and the full charge's clock reset) the
            # usual way once SOC, voltage and cell difference are there. Never
            # longer than the house-from-the-grid stretch itself.
            system_status, control_action = self._balance_hold_step(
                system_status, control_action, soc_now_percent, setpoint_w, charge_speed_kw)

            charge_kwh, charge_start_text, charge_stop_text = display.charge_display(
                self._full_charge_plan, self._negative_price_plan, self._spike_plan, self._low_charge_plan, current_price_unit, now
            )
            discharge_kwh, discharge_start_text, discharge_stop_text = display.discharge_display(
                self._negative_price_plan, self._spike_plan, self._high_discharge_plan, current_price_unit, now
            )
            # The Buy / Sell blocks of the status card (as of v0.5.0).
            card_plans = display.card_plans(
                self._full_charge_plan,
                self._negative_price_plan,
                self._spike_plan,
                self._low_charge_plan,
                self._high_discharge_plan,
                current_price_unit,
                now,
                battery_now_kwh,
                capacity_kwh,
                battery_forecast_adjusted,
                # The live readings for the balancing wait (as of v0.5.11).
                {
                    "max_hold_minutes": full_charge_max_hold_minutes,
                    "voltage_diff_mv": voltage_diff,
                    "balance_threshold_mv": plans.BALANCE_THRESHOLD_MV,
                    "battery_voltage": battery_voltage,
                    "target_voltage": full_charge_target_voltage,
                },
            )

            # every plan in time order, for the card's planning panel (as of 2026.11.19)
            card_plans["all"] = display.plan_overview(
                self._full_charge_plan, self._negative_price_plan, self._spike_plan,
                plans.with_spike_grid(self._low_charge_plan, self._spike_plan),
                self._high_discharge_plan, current_price_unit, now, capacity_kwh, plan_buy, plan_sell,
                solar=solar_forecast,
            )

            return {
                "battery_forecast_adjusted": battery_forecast_adjusted,
                "battery_forecast_adjusted_uncapped": battery_forecast_adjusted_uncapped,
                "card_plans": card_plans,
                "charge_kwh": charge_kwh,
                "charge_start_text": charge_start_text,
                "charge_stop_text": charge_stop_text,
                "control_action": control_action,
                "discharge_kwh": discharge_kwh,
                "discharge_start_text": discharge_start_text,
                "discharge_stop_text": discharge_stop_text,
                "forecast_with_negative_price": forecast_with_negative_price,
                "forecast_with_spike": forecast_with_spike,
                "solar_surplus": solar_surplus,
                "grid_use": display.grid_use_windows(plans.with_spike_grid(self._low_charge_plan, self._spike_plan), current_price_unit, now,
                                                     solar=solar_forecast),
                "solar_export_expected": export_expected,
                "system_status": system_status,
                "concept": (self._concept_last[1] if concept_key == self._concept_last[0]
                            else _concept(battery_forecast_adjusted, battery_forecast_adjusted_uncapped)),
            }

        def _concept(base: list[float], uncapped: list[float]) -> Optional[dict[str, Any]]:
            """The draft plan after the known prices (as of 2026.12.18), on
            top of the finished real plan. Only for the cards: whatever goes
            wrong here never touches the plan."""
            start = len(plan_buy)
            if concept_units <= start or not self._later_buy:
                return None
            try:
                buy = plan_buy + self._later_buy[: concept_units - start]
                rest = self._later_buy[concept_units - start:]
                sell = plan_sell + self.price_forecast.price[: concept_units - start]
                end = min(concept_units, len(buy), len(sell))
                buy, sell = buy[:end], sell[:end]

                def after(rates: Optional[list[float]]) -> Optional[list[float]]:
                    # nothing in the quarters the real plan is for
                    return None if rates is None else [0.0 if u < start else r for u, r in enumerate(rates)]

                rates = after(forecasting.grid_charge_rates(
                    net_energy, now, charge_speed_kw, max_battery_charge_speed_kw, end,
                    charge_efficiency, discharge_efficiency, night_kw=night_charge_kw,
                    house_efficiency=(house_ce, house_de), night_battery=night_battery))
                holds = after(forecasting.grid_use_rates(net_energy, now, end, house_de, max_battery_discharge_speed_kw)
                              if grid_use_rates is not None else None)
                imports = forecasting.grid_charge_imports(
                    rates, now, charge_speed_kw, charge_efficiency, night_kw=night_charge_kw,
                    night_battery=night_battery, net=net_energy, max_charge_kw=max_battery_charge_speed_kw,
                    house_efficiency=(house_ce, house_de))
                hour0 = current_price_unit - now.minute // 15
                first = max((start - hour0) // 4, 0)
                # the expected prices after the draft, like the real plan has
                # them after the known ones
                night = price_reference.night_estimate(buy, (end - start) / 4)
                later = pf.limit(rest, night) if rest and night is not None else night
                low_soon = min(base[first: first + 12] or [0.0]) < low_threshold_kwh
                draft = plans.compute_low_charge_plan(
                    None, current_price_unit, base, now, charge_speed_kw, low_plan_kwh, minimum_charge_target_kwh,
                    upper_limit_kwh, usage_forecast, sell, planning_horizon_hours, battery_now_kwh,
                    high_threshold_kwh=high_threshold_kwh, buy_price=buy, charge_efficiency=charge_efficiency,
                    discharge_efficiency=discharge_efficiency, floor_kwh=low_floor_kwh, floor_by_hour=reserve_plan,
                    peak_kwh=max(uncapped[: planning_horizon_hours + 1] or [battery_now_kwh]), charge_rates=rates,
                    charge_buffer_kwh=safety_buffer_kwh, min_charge_units=min_charge_units, hold_rates=holds,
                    hold_factor=discharge_efficiency, charge_imports=imports,
                    deficit=solar_mode["mode"] == forecasting.SOLAR_MODE_DEFICIT,
                    sun_extra=forecasting.solar_extra_p90(solar_p90, solar_forecast),
                    price_ref=None if low_soon else pf.cheap(rest), later_max=later)
                level, _ = forecasting.clip_at_capacity(
                    plans.compose_forecast_adjusted(base, draft, {"active": False}, current_price_unit, now,
                                                    upper_limit_kwh=upper_limit_kwh, battery_now_kwh=battery_now_kwh),
                    battery_now_kwh, upper_limit_kwh)
                planned, kwh = _planned_units(draft)
                planned = {u: k for u, k in planned.items() if u >= start}
                return {"start_unit": start, "end_unit": end, "planned": planned, "kwh": kwh, "buy": buy, "forecast": level}
            except Exception:  # noqa: BLE001 - only shown, never in the way of the plan
                self._concept_error()
                return None

        _planned = await self.hass.async_add_executor_job(_plans)
        battery_forecast_adjusted = _planned["battery_forecast_adjusted"]
        battery_forecast_adjusted_uncapped = _planned["battery_forecast_adjusted_uncapped"]
        card_plans = _planned["card_plans"]
        charge_kwh = _planned["charge_kwh"]
        charge_start_text = _planned["charge_start_text"]
        charge_stop_text = _planned["charge_stop_text"]
        control_action = _planned["control_action"]
        discharge_kwh = _planned["discharge_kwh"]
        discharge_start_text = _planned["discharge_start_text"]
        discharge_stop_text = _planned["discharge_stop_text"]
        forecast_with_negative_price = _planned["forecast_with_negative_price"]
        forecast_with_spike = _planned["forecast_with_spike"]
        solar_surplus = _planned["solar_surplus"]
        grid_use = _planned["grid_use"]
        export_expected = _planned["solar_export_expected"]
        self._concept_last = (concept_key, _planned["concept"])
        try:
            concept_attr = self._concept_result(_planned["concept"], current_price_unit, now, len(plan_buy))
        except Exception:  # noqa: BLE001 - only shown, never in the way of the plan
            self._concept_error()
            concept_attr = None
        system_status = _planned["system_status"]
        # A sensor that stopped updating (as of 2026.10.44): the battery SOC,
        # or the battery's power while the setpoint follows it - Standby
        # (idle) and a notice, until it updates again.
        night_loop_now = night_battery and forecasting.is_night_hour(now.hour)
        # (as of 2026.12.40) a charge or sale slower than the set speed: the
        # same loop holds the battery at it, also by day
        pace_kw = None
        if conf.get(CONF_BATTERY_POWER_ENTITY) and not ctest_busy and not self._other_plan_now(current_price_unit):
            if control_action == control.ACTION_CHARGE:
                pace_kw = pace.battery_kw(self._low_charge_plan, current_price_unit)
            elif control_action == control.ACTION_DISCHARGE:
                pace_kw = pace.battery_kw(self._high_discharge_plan, current_price_unit)
        frozen = self._frozen_sensors(
            conf, control_action in (control.ACTION_GRID_USE, control.ACTION_SOLAR_EXPORT) or night_loop_now or ctest_busy
            or pace_kw is not None)
        self.problems.report("sensor_frozen", bool(frozen), now, {"entity": ", ".join(frozen)})
        if frozen:
            system_status, control_action = "Standby", control.ACTION_IDLE
        # -- the yearly capacity test (as of 2026.12.25) --
        ctest_attr: Optional[dict[str, Any]] = None
        battery_forecast_shown = battery_forecast_adjusted
        try:
            ctest_do, battery_forecast_shown, ctest_attr = self._capacity_test_step(conf, now, {
                "now": now, "cur_unit": current_price_unit, "net": net_energy, "levels": battery_forecast_adjusted,
                "level_now": battery_now_kwh, "capacity": capacity_kwh, "high": high_threshold_kwh, "sell": plan_sell,
                "power": self._ctest_power_kw(conf),
                "night_power": float(night_discharge_kw or 0.0) if night_on else None,
                "max_charge": max_battery_charge_speed_kw, "house_ce": house_ce, "house_de": house_de,
                "ce": charge_efficiency, "de": discharge_efficiency, "reserve_hours": reserve_hours,
            }, solar_forecast, solar_attrs, soc_raw_percent, set_capacity_kwh, low_threshold_kwh, reserve_now_kwh,
                control_settings, card_plans, bool(frozen))
        except Exception:  # noqa: BLE001 - the planning goes on without the test
            _LOGGER.exception("ESS Manager (%s): the capacity test's step failed", self.entry.title)
            ctest_do = None
            if self.ctest.running:
                self.ctest._abort(now, "update_failed")
        if ctest_do == "running":
            system_status, control_action = "Capacity test", control.ACTION_CAPACITY_TEST
        elif ctest_do == "refill" and not frozen and control_action != control.ACTION_NEGATIVE_PRICE_CHARGE:
            # the first sun goes into the battery, the house takes the grid
            system_status, control_action = "House from grid", control.ACTION_GRID_USE
        if (control_action not in (control.ACTION_GRID_USE, control.ACTION_SOLAR_EXPORT, control.ACTION_CAPACITY_TEST)
                and not night_loop_now and pace_kw is None):
            self.watch.leave_loop(conf.get(CONF_BATTERY_POWER_ENTITY))
        if replan:
            # only what this cycle saw - a change made meanwhile still counts
            self._replan_requested = max(self._replan_requested - replan_seen, 0)

        # Problem notice (as of 2026.10.23): even with the plans the battery
        # runs into a dip below its (hard) minimum within the next 24 hours
        # that have prices and lie within the planning horizon - e.g. a
        # charge that can't fit.
        priced_hours = max((len(all_price) - current_price_unit) // 4, 0)
        floor_kwh = deficit_floor_kwh if deficit_floor_kwh is not None else low_threshold_kwh
        dip_floors = [max(floor_kwh, v) for v in reserve_plan]
        dip = below_minimum(
            battery_forecast_adjusted, dip_floors, min(24, priced_hours, planning_horizon_hours), max(0.3, 0.02 * capacity_kwh)
        )
        dip_placeholders = {}
        if dip is not None:
            at = units.shift(now.replace(minute=0, second=0, microsecond=0), timedelta(hours=dip[0] + 1))
            dip_placeholders = {
                "time": at.strftime("%H:%M"),
                "soc": f"{dip[1] / capacity_kwh * 100:.0f}" if capacity_kwh else "?",
                "minimum": f"{dip_floors[dip[0]] / capacity_kwh * 100:.0f}" if capacity_kwh else "?",
            }
        self.problems.report("battery_below_minimum", dip is not None and not (ctest_busy or self.ctest.busy), now,
                             dip_placeholders)

        await self._async_persist()

        # -- direct control ----------------------------------------------------
        # Always worked out (and shown), even with control off, so the
        # planned setpoint can be compared against an existing automation
        # before switching over. Only sent when a control mode is chosen and
        # the "Automatic control" switch is on.
        night_now = night_on and forecasting.is_night_hour(now.hour)
        control_power_kw = control.action_power_kw(
            control_action,
            # the night speeds limit every speed (as of 2026.10.27)
            forecasting.night_limit(charge_speed_kw, night_charge_kw) if night_now else charge_speed_kw,
            forecasting.night_limit(discharge_speed_kw, night_discharge_kw) if night_now else discharge_speed_kw,
            forecasting.night_limit(negative_price_charge_speed_kw, night_charge_kw) if night_now else negative_price_charge_speed_kw,
            forecasting.night_limit(spike_discharge_speed_kw, night_discharge_kw) if night_now else spike_discharge_speed_kw,
        )
        # the house from the grid at low prices (as of 2026.10.41): the grid
        # setpoint that keeps the battery at 0 W, worked out every minute
        if control_action == control.ACTION_GRID_USE:
            control_power_kw = self._grid_use_setpoint_kw(conf, control_settings)
        else:
            self._grid_use_kw = None
        # solar export (as of 2026.10.41): the battery keeps charging at
        # SOLAR_EXPORT_BATTERY_W (before a negative price window: 0 W, the
        # room stays free), the rest of the solar goes to the grid
        export_target_w = SOLAR_EXPORT_BATTERY_W
        if control_action == control.ACTION_SOLAR_EXPORT:
            neg = self._negative_price_plan or {}
            room = bool(neg.get("active")) and neg.get("solar_export_start_unit", -1) <= current_price_unit < neg.get("solar_export_end_unit", -1)
            export_target_w = 0.0 if room else SOLAR_EXPORT_BATTERY_W
            control_power_kw = self._solar_export_setpoint_kw(conf, control_settings, export_target_w)
        else:
            self._export_kw = None
        # the Victron charger (as of 2026.10.27): in a grid window of the
        # plugged-in car the grid setpoint goes up by what the car takes, so
        # the house battery stays out of it
        ev_offset_kw = (self._ev_grid_offset_kw(ev_victron, ev_entities, now) if ev_victron
                        else self._ev_charge_offset_kw(conf, control_action))
        if ev_victron is not None and not self.ev_auto(control_settings):
            # (as of 2026.11.52) charging by hand: from the grid, the setpoint
            # goes up by what the car takes; from the battery, nothing
            ev_offset_kw = evm.grid_offset_kw(
                self.ev_manual_source,
                _power_w(self.hass, ev_entities.get("power") or ev_victron.get("power_entity")))
        # the capacity test (as of 2026.12.25): the setpoint keeps the battery
        # discharging at the test's power, whatever the house or the car takes
        if control_action == control.ACTION_CAPACITY_TEST:
            ev_offset_kw = 0.0
            control_power_kw = self._ctest_setpoint_kw(conf, control_settings)
        else:
            self._ctest_kw = None
        # the night limit on the battery (as of 2026.11.22): the setpoint follows
        # the battery's power so it charges / gives at most the night speeds
        night_extra_kw = 0.0
        night_base_kw = control_power_kw
        if control_action not in (control.ACTION_CHARGE, control.ACTION_DISCHARGE):
            pace_kw = None              # the frozen sensor or the capacity test decided otherwise
        pace_limits = None
        if pace_kw is not None:
            if night_now:
                pace_kw = forecasting.night_limit(
                    pace_kw, night_charge_kw if control_action == control.ACTION_CHARGE else night_discharge_kw)
            # never selling for a slow charge, nor more from or to the grid than the set speed
            car_kw = self._ev_charge_offset_kw(conf, control_action)
            pace_limits = ((0.0, max(charge_speed_kw, 0.0) + car_kw)
                           if control_action == control.ACTION_CHARGE else (-max(discharge_speed_kw, 0.0), 0.0))
            # (as of 2026.12.42) trying a power above the set speed: not on top
            # of the car, and with the grid held near it, also when the
            # inverter or the battery can't do it
            set_kw = curves["charge" if control_action == control.ACTION_CHARGE else "discharge"].full_kw
            if pace_kw > set_kw and car_kw:
                pace_kw = set_kw
            elif pace_kw > set_kw:
                pace_limits = ((0.0, max(pace.GRID_ABOVE * pace_kw, pace_limits[1])) if control_action == control.ACTION_CHARGE
                               else (min(-pace_kw, pace_limits[0]), 0.0))
            night_base_kw = pace_kw if control_action == control.ACTION_CHARGE else -pace_kw
        if (night_loop_now or pace_kw is not None) and control_action not in (control.ACTION_GRID_USE, control.ACTION_SOLAR_EXPORT,
                                                     control.ACTION_CAPACITY_TEST):
            if self._ev_charge_offset_kw(conf, control_action):
                ev_offset_kw = 0.0          # the loop on the battery already covers the car
            control_power_kw, night_extra_kw = self._night_battery_kw(
                conf, control_settings, control_action, night_base_kw, night_discharge_kw or 0.0, pace_limits)
        else:
            self._night_loop = None
        await self.controller.async_apply(
            control_settings, control_action, control_power_kw, system_status, offset_kw=ev_offset_kw + night_extra_kw
        )
        self._ev_offset_w = ev_offset_kw * 1000.0 if control_settings.active and self.controller.enabled else 0.0
        # what the fast loop needs until the next cycle (as of 2026.10.41)
        self._loop_ts = dt_util.utcnow().timestamp()
        self._fast = (
            {"conf": conf, "action": control_action, "status": system_status, "offset_kw": ev_offset_kw,
             "export_target_w": export_target_w,
             # (as of 2026.11.22) the night limit on the battery: followed between the cycles too
             "night": None if self._night_loop is None else {"base_kw": night_base_kw, "discharge_kw": night_discharge_kw or 0.0,
                                                               "limits": pace_limits}}
            if control_action in (control.ACTION_GRID_USE, control.ACTION_SOLAR_EXPORT, control.ACTION_CAPACITY_TEST)
            or self._night_loop is not None else None
        )
        self._ev_charge_until = self._charge_until(conf, control_action, card_plans, control_settings)
        if ev_victron is not None and ev_victron.get("charger") == evc.CHARGER_ZAPPI:
            await self._async_zappi(conf, ev_entities, now, control_settings)
        elif ev_victron is not None:
            await self._async_ev_charger(conf, ev_entities, now, control_settings)
        if ev_victron is not None and isinstance(ev_attribute, dict):
            ev_attribute["manual"] = self._ev_manual_attr(conf, ev_victron, ev_entities, control_settings)
        await self._async_ev_send()
        await self._async_ctest_send()
        control_attr = self.controller.as_attribute(control_settings, control_action, control_power_kw)
        control_attr["manual"] = self._manual_setpoint_attr(conf, control_settings)
        self._report_control_problem(now)
        self._note_price_day(now, len(today_price), all_price, buy_price, price_incl["all_buy_price_incl"])
        self._maybe_measure_efficiency(conf, now)
        follow_attr = self._follow_step(
            conf, now, followed, soc_now_percent, low_threshold_kwh / capacity_kwh * 100.0 if capacity_kwh else 0.0,
            usage_forecast, card_plans, len(all_price))
        self._record_decision({
            "action": control_action,
            "power_kw": round(control_power_kw, 3),
            "value": control_attr.get("planned_value"),
            "unit": control_attr.get("unit"),
            "sending": control_attr.get("sending"),
            "status": system_status,
            "error": control_attr.get("last_error"),
            "soc_percent": round(soc_now_percent, 1),
            "price": all_price[current_price_unit] if 0 <= current_price_unit < len(all_price) else None,
            "night_limit": bool(night_now),
            # (as of 2026.11.22) the night limit on the battery: kW the grid covers above idle
            "night_grid_kw": night_extra_kw or None,
        })

        return {
            "system_status": system_status,
            "control_action": control_action,
            # The Battery action sensor's state: the control action, except
            # "balancing" while the full charge plan holds at 100% (still a
            # charge for direct control; as of v0.5.11).
            "battery_action": (
                "balancing"
                if control_action == control.ACTION_CHARGE
                and (self._full_charge_plan or {}).get("active")
                and (self._full_charge_plan or {}).get("phase") == "holding"
                else control_action
            ),
            "card_plans": card_plans,
            "control_power_kw": round(control_power_kw, 3),
            "control": control_attr,
            "follow": follow_attr,
            "efficiency": self._efficiency_attr(conf),
            "night_limit": {
                "enabled": night_on, "active_now": night_now, "from": f"{forecasting.NIGHT_FROM_HOUR:02d}:00",
                "until": f"{forecasting.NIGHT_UNTIL_HOUR:02d}:00", "charge_kw": night_charge_kw, "discharge_kw": night_discharge_kw,
            } if night_on else None,
            "battery_energy_kwh": battery_now_kwh,
            "battery_soc_percent": soc_now_percent,
            "low_threshold_kwh": low_threshold_kwh,
            "solar_mode": solar_mode,
            # the emergency reserve and the base load it's worked out from (as of 2026.12.14)
            "reserve": {
                "hours": reserve_hours,
                "base_load_kw": base_load.get("normal_kw"),
                "base_load_now_kw": base_load.get("now_kw"),
                "base_load_days": base_load.get("days", 0),
                "reserve_kwh": reserve_kwh,
                "now_kwh": reserve_now_kwh,
                "hours_left": round(battery_now_kwh * house_de / base_load["normal_kw"], 1) if base_load.get("normal_kw") else None,
                "refill_until": dt_util.as_local(dt_util.utc_from_timestamp(self._reserve_refill["until"])).isoformat() if self._reserve_refill else None,
                "floor_120h": reserve_floors,
            },
            "high_threshold_kwh": high_threshold_kwh,
            "capacity_kwh": capacity_kwh,
            "current_price_unit": current_price_unit,
            "all_price": all_price,
            # What buying costs per unit: price + (transport tariff x
            # factor) - the same as all_price without a tariff (v0.4.0).
            "all_buy_price": buy_price,
            "transport_tariff": transport_tariff,
            # prices including taxes (as of 2026.10.44) - what the planning
            # counts with and the price card shows: price_incl (the line and
            # how it was learned),
            # all_buy_price_incl (selling is the bare all_price)
            **price_incl,
            # the expected prices after the known ones (as of 2026.12.16) - price_forecast.py
            # the draft plan after the known prices, only shown (as of 2026.12.18) - concept.py
            "concept_plan": concept_attr,
            "price_forecast": price_forecast_attr and {"source": price_source.NAME, **price_forecast_attr},
            # what the battery saves (as of 2026.11.0) - the savings card
            "savings": self.savings.attribute(self._buy_line),
            # Where the "tomorrow" half of all_price begins (i.e. len(today's
            # own price list)) - lets a dashboard split all_price back into
            # its today/tomorrow halves by index without guessing a 96-unit
            # boundary (which can be wrong on a DST transition day), so the
            # price chart can be built entirely from this sensor instead of
            # also referencing the raw price entity directly.
            "today_price_units": len(today_price),
            "solar_120h": solar_forecast,
            # the high side of the solar forecast (Helios p90 / Solcast
            # pv_estimate90) per hour, None without one (as of 2026.11.46):
            # diagnostics only, not a sensor attribute
            "solar_120h_p90": solar_p90,
            # Today's measured hours for the battery card (as of v0.5.1).
            "history_today": self._history_today(now, merged_solar_points),
            "energy_usage_120h": usage_forecast,
            "usage_correction": self._usage_short,
            "usage_source": usage_source,
            "usage_history": self._usage_history,
            "energy_dashboard_sources": (
                self._energy_dashboard_sources if usage_source == USAGE_SOURCE_ENERGY_DASHBOARD else None
            ),
            "net_energy_120h": net_energy,
            # The electric car's sessions and forecast (as of 2026.10.11) -
            # ev_runtime.EvRuntime.update; None while the EV is switched off.
            "ev": ev_attribute,
            # The heat pump model (as of 2026.10.16) - heatpump_runtime.
            "heat_pump": hp_attribute,
            # The forecast check (as of 2026.10.22) - the forecast check card.
            "forecast_check": self.acc.attribute(buffer_info, self.auto_buffer_entity_id),
            # problems going on and whether they became a Repairs notice (2026.10.23)
            "problems": self.problems.active(),
            # (2026.11.64) where the prices came from: the sensor, or the stored
            # lists while it has none; `problem` once two reloads didn't help (card label)
            "price_source": {
                "source": self.price_cache.source,
                "tomorrow_source": self.price_cache.tomorrow_source,
                # which prices come from the price forecast's source (2026.12.19)
                **({"reserve": in_reserve, "reserve_name": price_source.NAME}
                   if (in_reserve := [k for k, v in (("today", self.price_cache.source),
                                                     ("tomorrow", self.price_cache.tomorrow_source)) if v == "reserve"])
                   else {}),
                # its prices are the price source, and the days the sensor stands in (2026.12.20)
                **({"main": price_source.NAME, "backup": [
                    k for k, v in (("today", self.price_cache.source), ("tomorrow", self.price_cache.tomorrow_source))
                    if v in ("sensor", "cached")]} if conf.get(CONF_PRICE_FORECAST) == price_source.SOURCE_MAIN else {}),
                "problem": bool(self._prices.get("problem")),
                "known_until": self._prices.get("known_until"),
            },
            "battery_forecast": battery_forecast,
            "battery_forecast_with_negative_price": forecast_with_negative_price,
            "battery_forecast_with_spike": forecast_with_spike,
            "battery_forecast_adjusted": battery_forecast_shown,
            "battery_forecast_adjusted_uncapped": battery_forecast_adjusted_uncapped,
            "capacity_test": ctest_attr,
            "solar_surplus": solar_surplus,
            "grid_use": grid_use,
            "grid_use_enabled": bool(conf.get(CONF_ENABLE_GRID_USE_PLAN)),
            "solar_export_expected": export_expected,
            "negative_price_plan": self._negative_price_plan,
            "spike_plan": self._spike_plan,
            "low_charge_plan": self._low_charge_plan,
            "price_reference": self._price_reference_attr,
            "high_discharge_plan": self._high_discharge_plan,
            "full_charge_plan": self._full_charge_plan,
            "cell_voltage_differential_mv": voltage_diff,
            "battery_voltage": battery_voltage,
            "time_since_full_charge_days": round(time_since_full_days, 2),
            "planning_horizon_hours": planning_horizon_hours,
            "charge_energy_kwh": charge_kwh,
            "charge_start_time": charge_start_text,
            "charge_stop_time": charge_stop_text,
            "discharge_energy_kwh": discharge_kwh,
            "discharge_start_time": discharge_start_text,
            "discharge_stop_time": discharge_stop_text,
            "spike_status_text": display.spike_status_text(self._spike_plan),
            "negative_price_status_text": display.negative_price_status_text(self._negative_price_plan),
            "next_full_charge_in_days": display.next_full_charge_in_days(
                full_charge_interval_days, time_since_full_days
            ),
        }
