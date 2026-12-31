"""Sensor platform: one rich "status" sensor carrying every forecast array
and plan dict as attributes (for dashboard/ApexCharts compatibility with
the original template-sensor dashboard), plus a handful of standalone
sensors for the values most useful directly in automations or history
graphs.
"""
from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import MATCH_ALL, EntityCategory
from homeassistant.util import dt as dt_util
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_BATTERY_SOC_ENTITY, DOMAIN, FLOOR_PLAN, HP_STEERING_PLAN, NUMBER_DEFINITIONS, plan_for_entity_key
from .coordinator import EssManagerCoordinator
from .visibility import async_sync_visibility

# Attributes carried on the main status sensor - matches (renamed to
# snake_case) the original template sensor's attribute set, so the
# dashboard/ApexCharts data_generator scripts only need their entity_id and
# attribute-name references updated, not their logic.
STATUS_ATTRIBUTES = [
    "battery_energy_kwh",
    "battery_soc_percent",
    "low_threshold_kwh",
    "high_threshold_kwh",
    "capacity_kwh",
    "current_price_unit",
    "all_price",
    # Buying costs price + transport (as of v0.4.0) - see transport.py.
    "all_buy_price",
    "transport_tariff",
    # prices including taxes (as of 2026.10.44) - price_incl.py
    "price_incl",
    "all_buy_price_incl",
    # the expected prices after the known ones (as of 2026.12.16) - price_forecast.py
    "price_forecast",
    # the draft plan after the known prices (as of 2026.12.18) - concept.py
    "concept_plan",
    "today_price_units",
    "solar_120h",
    "energy_usage_120h",
    # the short-term usage correction (as of 2026.11.33)
    "usage_correction",
    # Today's measured hours for the battery card (as of v0.5.1).
    "history_today",
    "usage_source",
    "energy_dashboard_sources",
    "net_energy_120h",
    "battery_forecast",
    "battery_forecast_with_negative_price",
    "battery_forecast_with_spike",
    "battery_forecast_adjusted",
    "battery_forecast_adjusted_uncapped",
    "solar_surplus",
    # the house from the grid at low prices (as of 2026.10.41)
    "grid_use",
    # whether it's switched on (as of 2026.11.17 - the status card's grid block)
    "grid_use_enabled",
    "solar_export_expected",
    "negative_price_plan",
    "spike_plan",
    "low_charge_plan",
    # the emergency reserve per forecast hour (as of 2026.12.14) - reserve.py
    "reserve",
    # the yearly capacity test (as of 2026.12.25) - capacity_test.py
    "capacity_test",
    # the reference price of the last week (as of 2026.11.50) - price_reference.py
    "price_reference",
    "high_discharge_plan",
    "full_charge_plan",
    "cell_voltage_differential_mv",
    "battery_voltage",
    "time_since_full_charge_days",
    "planning_horizon_hours",
    "charge_energy_kwh",
    "charge_start_time",
    "charge_stop_time",
    "discharge_energy_kwh",
    "discharge_start_time",
    "discharge_stop_time",
    # Direct control (as of v0.2.14): the action behind the Status, the
    # battery power it stands for (kW, + = charge), and what was sent.
    "control_action",
    "control_power_kw",
    "control",
    # whether the inverter follows the setpoint (as of 2026.12.24.1) - follow.py
    "follow",
    "efficiency",
    "night_limit",
    # The status card's Buy / Sell blocks (as of v0.5.0) - display.card_plans.
    "card_plans",
    # The electric car's sessions (as of 2026.10.11) - the EV card.
    "ev",
    # The heat pump model (as of 2026.10.16) - the heat pump card.
    "heat_pump",
    # The forecast check (as of 2026.10.22) - the forecast check card.
    "forecast_check",
]

# The value sensors the status dashboard card shows (as of v0.4.4) - their
# entity_ids go into the Status sensor's `card_entities` attribute, so the
# card finds them whatever they were renamed to.
CARD_ENTITY_KEYS = (
    "battery_action",
    "charge_start",
    "charge_amount",
    "charge_stop",
    "discharge_start",
    "discharge_amount",
    "discharge_stop",
    "spike_status",
    "negative_price_status",
    # what the battery saves (as of 2026.11.0) - the savings card
    "savings",
)

# The tunables on the status card's settings screen (as of 2026.12.24), as
# `card_entities.settings` ({key: entity_id}) - without those of a plan that's
# switched off in Configure. The heat pump's are on its own card.
CARD_SETTING_KEYS = tuple(d[0] for d in NUMBER_DEFINITIONS if plan_for_entity_key(d[0]) not in (HP_STEERING_PLAN, FLOOR_PLAN))


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: EssManagerCoordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    device_info = hass.data[DOMAIN][entry.entry_id]["device_info"]

    entities: list[SensorEntity] = [
        EssManagerStatusSensor(coordinator, entry, device_info),
        EssManagerValueSensor(
            coordinator, entry, device_info, "battery_level_kwh", "Battery level", "battery_energy_kwh", "kWh", "mdi:battery"
        ),
        EssManagerValueSensor(
            coordinator,
            entry,
            device_info,
            "next_full_charge_in_days",
            "Next full charge in",
            "next_full_charge_in_days",
            "d",
            "mdi:calendar-clock",
        ),
        EssManagerValueSensor(
            coordinator, entry, device_info, "spike_status", "Spike status", "spike_status_text", None, "mdi:flash-alert"
        ),
        EssManagerValueSensor(
            coordinator,
            entry,
            device_info,
            "negative_price_status",
            "Negative price status",
            "negative_price_status_text",
            None,
            "mdi:sale",
        ),
        EssManagerValueSensor(
            coordinator, entry, device_info, "charge_amount", "Charge amount", "charge_energy_kwh", "kWh", "mdi:battery-plus"
        ),
        EssManagerValueSensor(
            coordinator, entry, device_info, "charge_start", "Charge start", "charge_start_time", None, "mdi:clock-start"
        ),
        EssManagerValueSensor(
            coordinator, entry, device_info, "charge_stop", "Charge stop", "charge_stop_time", None, "mdi:clock-end"
        ),
        EssManagerValueSensor(
            coordinator,
            entry,
            device_info,
            "discharge_amount",
            "Discharge amount",
            "discharge_energy_kwh",
            "kWh",
            "mdi:battery-minus",
        ),
        EssManagerValueSensor(
            coordinator, entry, device_info, "discharge_start", "Discharge start", "discharge_start_time", None, "mdi:clock-start"
        ),
        EssManagerValueSensor(
            coordinator, entry, device_info, "discharge_stop", "Discharge stop", "discharge_stop_time", None, "mdi:clock-end"
        ),
        # What direct control sends (or would send, with control off):
        # battery power in kW, + = charge, - = discharge, 0 = idle.
        EssManagerValueSensor(
            coordinator,
            entry,
            device_info,
            "planned_setpoint",
            "Planned setpoint",
            "control_power_kw",
            "kW",
            "mdi:transmission-tower",
        ),
        EssManagerUsageHistorySensor(coordinator, entry, device_info),
        EssManagerSolarModeSensor(coordinator, entry, device_info),
        EssManagerBatteryActionSensor(coordinator, entry, device_info),
        EssManagerHeatPumpSensor(coordinator, entry, device_info),
        EssManagerBufferAdviceSensor(coordinator, entry, device_info),
        EssManagerBaseLoadSensor(coordinator, entry, device_info),
        EssManagerFloorStageSensor(coordinator, entry, device_info),
        EssManagerSavingsSensor(coordinator, entry, device_info),
    ]
    async_add_entities(entities)


class EssManagerStatusSensor(CoordinatorEntity[EssManagerCoordinator], SensorEntity):
    """The main sensor - its state is system_status, and it carries every
    forecast array / plan dict the dashboard cards need as attributes.
    """

    _attr_has_entity_name = True
    _attr_name = "Status"
    _attr_icon = "mdi:home-battery"
    # its attributes (forecasts, plans, prices - ~15 KB, new every minute)
    # stay out of the recorder (as of 2026.10.44): nothing reads their
    # history, and on a Raspberry Pi's SD card that's a lot of writing
    _unrecorded_attributes = frozenset({MATCH_ALL})

    def __init__(self, coordinator: EssManagerCoordinator, entry: ConfigEntry, device_info: DeviceInfo) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_status"
        self._entry_id = entry.entry_id
        self._entry = entry
        self._attr_device_info = device_info

    @property
    def native_value(self) -> str | None:
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.get("system_status")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        if self.coordinator.data is None:
            return {}
        attributes = {key: self.coordinator.data.get(key) for key in STATUS_ATTRIBUTES}
        attributes["card_entities"] = self._card_entities()
        return attributes

    def _card_entities(self) -> dict[str, Any]:
        """{key: entity_id} of the entities the dashboard cards read."""
        if self.hass is None:
            return {}
        registry = er.async_get(self.hass)
        found = {}
        for key in CARD_ENTITY_KEYS:
            entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"{self._entry_id}_{key}")
            if entity_id:
                found[key] = entity_id
        switch_id = registry.async_get_entity_id("switch", DOMAIN, f"{self._entry_id}_automatic_control")
        if switch_id:
            found["automatic_control"] = switch_id
        # The battery's SOC sensor: its history is the battery card's
        # measured SOC line (as of v0.5.1).
        soc_entity = {**self._entry.data, **self._entry.options}.get(CONF_BATTERY_SOC_ENTITY)
        if soc_entity:
            found["battery_soc"] = soc_entity
        found["settings"] = self._card_settings(registry)
        return found

    def _card_settings(self, registry: er.EntityRegistry) -> dict[str, str]:
        found = {}
        for key in CARD_SETTING_KEYS:
            plan = plan_for_entity_key(key)
            if plan is not None and not self.coordinator.plan_enabled(plan):
                continue
            entity_id = registry.async_get_entity_id("number", DOMAIN, f"{self._entry_id}_{key}")
            if entity_id:
                found[key] = entity_id
        switch_id = registry.async_get_entity_id("switch", DOMAIN, f"{self._entry_id}_automatic_safety_buffer")
        if switch_id:
            found["automatic_safety_buffer"] = switch_id
        switch_id = registry.async_get_entity_id("switch", DOMAIN, f"{self._entry_id}_capacity_test")
        if switch_id:
            found["capacity_test"] = switch_id
        switch_id = registry.async_get_entity_id("switch", DOMAIN, f"{self._entry_id}_share_diagnostics")
        if switch_id:
            found["share_diagnostics"] = switch_id
        for key in ("dynamic_charge", "dynamic_discharge", "try_powers", "try_to_max"):
            switch_id = registry.async_get_entity_id("switch", DOMAIN, f"{self._entry_id}_{key}")
            if switch_id:
                found[key] = switch_id
        return found


class EssManagerValueSensor(CoordinatorEntity[EssManagerCoordinator], SensorEntity):
    """A single flattened display value read straight from coordinator.data."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: EssManagerCoordinator,
        entry: ConfigEntry,
        device_info: DeviceInfo,
        key: str,
        name: str,
        data_key: str,
        unit: str | None,
        icon: str,
    ) -> None:
        super().__init__(coordinator)
        self._data_key = data_key
        # Plan-specific sensors are hidden while their plan is switched off
        # in Configure - see visibility.py.
        self._plan = plan_for_entity_key(key)
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_name = name
        self._attr_native_unit_of_measurement = unit
        self._attr_icon = icon
        self._attr_device_info = device_info

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._async_sync_visibility()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._async_sync_visibility()
        super()._handle_coordinator_update()

    @callback
    def _async_sync_visibility(self) -> None:
        if self._plan is not None:
            async_sync_visibility(self, self.coordinator.plan_enabled(self._plan))

    @property
    def native_value(self) -> Any:
        if self.coordinator.data is None:
            return None
        value = self.coordinator.data.get(self._data_key)
        if value is not None:
            return value
        # charge/discharge amount and start/stop time are legitimately
        # None whenever no plan is currently active - that's the normal,
        # frequent case, not an error, so every one of these sensors shows
        # the same "-" placeholder rather than "unknown". A sensor with a
        # unit of measurement (kWh, d) can't safely report "-" while its
        # unit is still set, though: Home Assistant treats a unit as a
        # promise that the state is numeric and raises instead of just
        # showing "unknown"/the placeholder if it ever gets a non-numeric
        # string while a (unit-convertible) unit like kWh is attached. See
        # native_unit_of_measurement below, which hides the unit for
        # exactly this case so "-" is safe to return unconditionally here.
        return "-"

    @property
    def native_unit_of_measurement(self) -> str | None:
        # Mirrors native_value: hide the configured unit whenever there's
        # nothing to show, so the placeholder "-" above is never paired
        # with a unit Home Assistant would try to numerically validate.
        if self.coordinator.data is not None and self.coordinator.data.get(self._data_key) is None:
            return None
        return self._attr_native_unit_of_measurement


class EssManagerUsageHistorySensor(CoordinatorEntity[EssManagerCoordinator], SensorEntity):
    """How much history the household usage forecast is based on (as of
    v0.3.5) - a diagnostic sensor of its own, so the Status sensor that
    automations trigger on stays untouched.

    State: "OK" (every forecast hour has a same-weekday average), "Short
    history" (some hours use the average of the last days, e.g. a statistic
    or sensor younger than a week) or "No history" (some hours have no data
    at all and count as 0 kWh). The attributes give the hour counts.
    """

    _attr_has_entity_name = True
    _attr_name = "Usage forecast history"
    _attr_icon = "mdi:history"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: EssManagerCoordinator, entry: ConfigEntry, device_info: DeviceInfo) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_usage_forecast_history"
        self._attr_device_info = device_info

    def _history(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.get("usage_history")

    @property
    def native_value(self) -> str | None:
        history = self._history()
        return history.get("status") if history else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        history = self._history()
        if not history:
            return {}
        return {key: value for key, value in history.items() if key != "status"}


class EssManagerSolarModeSensor(CoordinatorEntity[EssManagerCoordinator], SensorEntity):
    """Solar deficit or surplus (as of v0.4.2) - which minimum SOC is in
    use (see forecasting.compute_solar_mode). A sensor of its own, so the
    Status sensor that automations trigger on stays untouched.

    State: "Deficit" (the raw forecast runs empty before solar fills the
    battery: the higher solar-deficit minimum applies) or "Surplus" (the
    lower solar-surplus minimum applies). Attributes: the minimum in use,
    both minimums, in how many hours the raw forecast runs empty / goes
    above 100% (None = not within the 121-hour forecast), and `held` - true
    when neither happens and the previous mode is simply kept.
    """

    _attr_has_entity_name = True
    _attr_name = "Solar mode"

    def __init__(self, coordinator: EssManagerCoordinator, entry: ConfigEntry, device_info: DeviceInfo) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_solar_mode"
        self._attr_device_info = device_info

    def _mode(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.get("solar_mode")

    @property
    def native_value(self) -> str | None:
        mode = self._mode()
        return mode["mode"].capitalize() if mode else None

    @property
    def icon(self) -> str:
        mode = self._mode()
        return "mdi:weather-sunny" if mode and mode["mode"] == "surplus" else "mdi:weather-cloudy"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        mode = self._mode()
        if not mode:
            return {}
        return {
            "min_soc_percent": mode["min_soc_percent"],
            "min_soc_deficit_percent": mode["min_soc_deficit_percent"],
            "min_soc_surplus_percent": mode["min_soc_surplus_percent"],
            "empty_in_hours": mode["empty_hour"],
            "full_in_hours": mode["full_hour"],
            # between 0% and 100% all along: the previous mode is kept
            "held": mode.get("held", False),
        }


class EssManagerBatteryActionSensor(CoordinatorEntity[EssManagerCoordinator], SensorEntity):
    """What the battery is told to do right now (as of v0.5.0): idle,
    charge, discharge, negative_price_charge or spike_discharge - the
    action behind the Status - or, as of v0.5.11, balancing (the full
    charge plan holding at 100% while the cells balance; a charge for
    direct control). Unlike the Status ("Actief" for both charging
    and discharging) it tells them apart, and its history draws the status
    card's timeline. Recorded like any sensor; the Status is unchanged.
    """

    _attr_has_entity_name = True
    _attr_name = "Battery action"
    _attr_icon = "mdi:battery-sync"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["idle", "charge", "discharge", "negative_price_charge", "spike_discharge", "balancing",
                     # as of 2026.10.41
                     "grid_use", "solar_export",
                     # as of 2026.12.25
                     "capacity_test"]

    def __init__(self, coordinator: EssManagerCoordinator, entry: ConfigEntry, device_info: DeviceInfo) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_battery_action"
        self._attr_device_info = device_info

    @property
    def native_value(self) -> str | None:
        if self.coordinator.data is None:
            return None
        action = self.coordinator.data.get("battery_action", self.coordinator.data.get("control_action"))
        return action if action in self._attr_options else "idle"


class EssManagerHeatPumpSensor(CoordinatorEntity[EssManagerCoordinator], SensorEntity):
    """The heat pump model (as of 2026.10.16) - see heatpump.py. State:
    active (the model forecasts the heat pump), learning (too few heating
    days: the 6-week average as before), summer (no heating in the coming
    days: only the daily base) or fallback (a poor fit or no weather
    forecast). Attributes: the model's figures, the correction, the journal.
    Hidden while the heat pump is switched off in Configure."""

    _attr_has_entity_name = True
    _attr_name = "Heat pump model"
    _attr_icon = "mdi:heat-pump-outline"
    # the journal and the model's figures: out of the recorder too (2026.10.44)
    _unrecorded_attributes = frozenset({MATCH_ALL})
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["active", "learning", "summer", "fallback"]

    def __init__(self, coordinator: EssManagerCoordinator, entry: ConfigEntry, device_info: DeviceInfo) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_heat_pump_model"
        self._attr_device_info = device_info
        self._plan = plan_for_entity_key("heat_pump_model")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._async_sync_visibility()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._async_sync_visibility()
        super()._handle_coordinator_update()

    @callback
    def _async_sync_visibility(self) -> None:
        if self._plan is not None:
            async_sync_visibility(self, self.coordinator.plan_enabled(self._plan))

    def _hp(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.get("heat_pump")

    @property
    def native_value(self) -> str | None:
        hp = self._hp()
        return hp.get("state") if hp else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        hp = self._hp()
        if not hp:
            return {}
        return {
            **(hp.get("model") or {}),
            "meter": hp.get("meter"),
            "used": hp.get("used"),
            "correction": hp.get("correction"),
            "setpoint_change_c": hp.get("setpoint_change_c"),
            "heating_days": hp.get("heating_days"),
            "journal_days": hp.get("journal_days"),
            "oldest_day": hp.get("oldest_day"),
            "fitted_day": hp.get("fitted_day"),
            "forecast_days_kwh": [d.get("kwh") for d in hp.get("days") or []],
            "weather_days": hp.get("weather_days"),
            # as of 2026.10.16 (also): the house's cooling and its own heat now
            "thermal": hp.get("thermal"),
            "house": hp.get("house"),
            # the house hour by hour (2026.10.17)
            "hourly_stage": (hp.get("house_model") or {}).get("stage"),
            "hourly_review": (hp.get("house_model") or {}).get("review"),
            "cop": (hp.get("house_model") or {}).get("cop"),
            "steering_setpoint": (hp.get("house_model") or {}).get("setpoint_now"),
        }


class EssManagerSavingsSensor(CoordinatorEntity[EssManagerCoordinator], SensorEntity):
    """What the battery saved this month (as of 2026.11.0) - savings.py.
    State: the saving this calendar month so far (incl today), in the
    currency of Home Assistant. Attributes: per day what was bought and sold
    with the battery and without, today's quarters - for the savings card."""

    _attr_has_entity_name = True
    _attr_name = "Savings this month"
    _attr_icon = "mdi:piggy-bank-outline"
    _attr_device_class = SensorDeviceClass.MONETARY
    _unrecorded_attributes = frozenset({MATCH_ALL})

    def __init__(self, coordinator: EssManagerCoordinator, entry: ConfigEntry, device_info: DeviceInfo) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_savings"
        self._attr_device_info = device_info

    def _data(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.get("savings")

    @property
    def native_unit_of_measurement(self) -> str | None:
        return self.hass.config.currency if self.hass else None

    @property
    def native_value(self) -> float | None:
        data = self._data()
        if not data or data.get("status") != "ok":
            return None
        month = dt_util.now().date().isoformat()[:7]
        rows = [r for r in data.get("days") or [] if r[0].startswith(month)]
        if data.get("today") and data["today"]["row"][0].startswith(month):
            rows.append(data["today"]["row"])
        if not rows:
            return None
        # (as of 2026.11.8) plus the change of the battery's stock
        return round(sum((r[6] - r[8]) - (r[2] - r[4]) + (r[9] if len(r) > 9 else 0.0) for r in rows), 2)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return dict(self._data() or {})


class EssManagerBufferAdviceSensor(CoordinatorEntity[EssManagerCoordinator], SensorEntity):
    """Safety buffer advice (as of 2026.10.22) - the forecast check's advice
    in % of the capacity: the smallest buffer that would have covered 95 %
    of the last 28 days. Unknown until 14 days are measured. Attributes: the
    buffer in use, the number's value, whether it's automatic, how often
    the number and the advice would have been enough."""

    _attr_has_entity_name = True
    _attr_name = "Safety buffer advice"
    _attr_icon = "mdi:shield-check-outline"
    _attr_native_unit_of_measurement = "%"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: EssManagerCoordinator, entry: ConfigEntry, device_info: DeviceInfo) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_safety_buffer_advice"
        self._attr_device_info = device_info

    def _buffer(self) -> dict[str, Any]:
        if self.coordinator.data is None:
            return {}
        return ((self.coordinator.data.get("forecast_check") or {}).get("buffer")) or {}

    @property
    def native_value(self) -> float | None:
        return self._buffer().get("advice")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        b = self._buffer()
        return {
            "buffer_in_use": b.get("effective"),
            "number_value": b.get("manual"),
            "automatic": b.get("auto"),
            "days_measured": b.get("days"),
            "days_needed": b.get("min_days"),
            "number_covered_pct": b.get("coverage_manual"),
            "advice_covered_pct": b.get("coverage_advice"),
        }


class EssManagerBaseLoadSensor(CoordinatorEntity[EssManagerCoordinator], SensorEntity):
    """Base load (as of 2026.12.14) - what the house always uses, from the
    same statistics as the usage forecast, over the last 14 days (see
    reserve.py). Attributes: the normal level (what the emergency reserve
    counts with), what runs on top of it now, and the reserve."""

    _attr_has_entity_name = True
    _attr_name = "Base load"
    _attr_icon = "mdi:home-lightning-bolt-outline"
    _attr_native_unit_of_measurement = "kW"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator: EssManagerCoordinator, entry: ConfigEntry, device_info: DeviceInfo) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_base_load"
        self._attr_device_info = device_info

    def _reserve(self) -> dict[str, Any]:
        return (self.coordinator.data or {}).get("reserve") or {}

    @property
    def native_value(self) -> float | None:
        return self._reserve().get("base_load_now_kw")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        r = self._reserve()
        now_kw, normal = r.get("base_load_now_kw"), r.get("base_load_kw")
        return {
            "normal_kw": normal,
            "extra_kw": round(now_kw - normal, 3) if now_kw is not None and normal is not None else None,
            "days_measured": r.get("base_load_days"),
            "hours_left": r.get("hours_left"),
            "reserve_hours": r.get("hours"),
            "reserve_kwh": r.get("reserve_kwh"),
            "reserve_now_kwh": r.get("now_kwh"),
            "refill_until": r.get("refill_until"),
        }


class EssManagerFloorStageSensor(CoordinatorEntity[EssManagerCoordinator], SensorEntity):
    """Floor control stage (as of 2026.10.23): what runs right now - off (not
    set up), watch, setpoint, full or cooling (the heat pump cools: floor
    control leaves it alone). The fallback automation copies the
    thermostat's helper switch to the heat pump's heat demand whenever this
    isn't "full" - also while it's unavailable (ESS Manager stopped or a
    cycle failed), so the thermostat takes over by itself."""

    _attr_has_entity_name = True
    _attr_name = "Floor control stage"
    _attr_icon = "mdi:heating-coil"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["off", "watch", "setpoint", "full", "cooling"]

    def __init__(self, coordinator: EssManagerCoordinator, entry: ConfigEntry, device_info: DeviceInfo) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_floor_control_stage"
        self._attr_device_info = device_info

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._async_sync_visibility()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._async_sync_visibility()
        super()._handle_coordinator_update()

    @callback
    def _async_sync_visibility(self) -> None:
        async_sync_visibility(self, self.coordinator.floor_configured())

    def _floor(self) -> dict[str, Any]:
        hp = (self.coordinator.data or {}).get("heat_pump") or {}
        return hp.get("floor") or {}

    @property
    def native_value(self) -> str:
        floor = self._floor()
        return floor.get("stage") or "off"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        floor = self._floor()
        if not floor:
            return {}
        now = floor.get("now") or {}
        return {
            "mode": floor.get("mode"),
            "waiting_for": floor.get("waiting"),
            "would_heat": now.get("would_heat"),
            "reason": now.get("reason"),
            "planned_power_kw": now.get("plan_kw"),
            "return_setpoint_planned": now.get("sp_planned"),
            "heat_owed_kwh": now.get("debt_kwh"),
        }
