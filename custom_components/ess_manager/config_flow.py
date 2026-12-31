"""Config flow: lets the user pick their own battery/price/solar/usage
entities and seed values for the tunables (which then become `number`
entities - see number.py) instead of anything being hardcoded to one
person's Victron/Nordpool/Solcast setup.

The household usage forecast has two sources (as of v0.3.0): the Energy
dashboard's grid/solar/battery statistics (energy_source.py), or one or
more home-energy-consumption sensors. Each gets its own page after the
first one - see _EssManagerSteps for the page order.
"""
from __future__ import annotations

import uuid
from typing import Any, Optional

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er, selector

from .const import (
    CONF_BATTERY_CAPACITY_KWH,
    CONF_BATTERY_SOC_ENTITY,
    CONF_BATTERY_VOLTAGE_ENTITY,
    CONF_CHARGE_SPEED_KW,
    CONF_CONTROL_IDLE_VALUE,
    CONF_CONTROL_MODE,
    CONF_CONTROL_SIGN,
    CONF_CONTROL_TARGET_ENTITY,
    CONF_CONTROL_UNIT,
    CONTROL_MODE_NUMBER,
    CONTROL_MODE_OFF,
    DEFAULT_CONTROL_IDLE_VALUE,
    DEFAULT_CONTROL_MODE,
    DEFAULT_CONTROL_SIGN,
    DEFAULT_CONTROL_UNIT,
    CONF_DAYS_SINCE_FULL_CHARGE_ENTITY,
    CONF_DISCHARGE_SPEED_KW,
    CONF_ENABLE_FULL_CHARGE_PLAN,
    CONF_ENABLE_NEGATIVE_PRICE_PLAN,
    CONF_ENABLE_SPIKE_PLAN,
    CONF_ENABLE_GRID_USE_PLAN,
    DEFAULT_ENABLE_GRID_USE_PLAN,
    CONF_BATTERY_POWER_ENTITY,
    CONF_PRICE_FORECAST,
    CONF_PRICE_INCL_MODE,
    CONF_PRICE_INCL_ENTITY,
    CONF_PRICE_PURCHASE_FEE,
    CONF_PRICE_ENERGY_TAX,
    CONF_PRICE_VAT_PERCENT,
    DEFAULT_PRICE_VAT_PERCENT,
    CONF_BATTERY_POWER_SIGN,
    BATTERY_POWER_CHARGE_POSITIVE,
    BATTERY_POWER_DISCHARGE_POSITIVE,
    CONF_GRID_POWER_ENTITY,
    CONF_GRID_POWER_SIGN,
    GRID_POWER_EXPORT_POSITIVE,
    GRID_POWER_IMPORT_POSITIVE,
    CONF_INVERTER_AC_IN_ENTITIES,
    CONF_INVERTER_AC_OUT_ENTITIES,
    CONF_INVERTER_DC_SOLAR,
    CONF_EV_CARS,
    CONF_EV_CHARGER,
    CONF_EV_NOTIFY,
    CONF_EV_VICTRON_DEVICE,
    CONF_EV_ZAPPI_DEVICE,
    CONF_FLOOR_QUBE_DEVICE,
    QUBE_DOMAIN,
    DEFAULT_EV_CHARGER,
    EV_CHARGER_SENSORS,
    EV_CHARGER_VICTRON,
    EV_CHARGER_ZAPPI,
    MYENERGI_DOMAIN,
    VICTRON_GX_DOMAIN,
    CONF_HP_COOL_ENTITIES,
    CONF_HP_ENABLED,
    CONF_HP_HEAT_ENTITIES,
    CONF_HP_INDOOR_ENTITY,
    CONF_HP_METER,
    CONF_HP_OUTDOOR_ENTITY,
    CONF_HP_SETPOINT_ENTITY,
    CONF_HP_COP_ENTITY,
    CONF_HP_THERMAL_ENTITY,
    CONF_HP_ELECTRIC_TOTAL_ENTITY,
    CONF_HP_BUFFER_ENABLED,
    DEFAULT_HP_BUFFER_ENABLED,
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
    CONF_FLOOR_SUPPLY_ENTITY,
    DEFAULT_FLOOR_ENABLED,
    FLOOR_REQUIRED,
    CONF_HP_HOURLY_ENABLED,
    DEFAULT_HP_HOURLY_ENABLED,
    CONF_HP_TOTAL_ENTITY,
    CONF_HP_WEATHER_ENTITY,
    CONF_HP_WIND_DIR_ENTITY,
    CONF_HP_WIND_ENTITY,
    DEFAULT_HP_ENABLED,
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
    DEFAULT_EV_ENABLED,
    DEFAULT_EV_MAX_CURRENT,
    DEFAULT_EV_MIN_CURRENT,
    DEFAULT_EV_PHASES,
    DEFAULT_EV_PREDICT,
    DEFAULT_EV_CHARGE_EFFICIENCY,
    DEFAULT_EV_TARGET_SOC,
    EV_MAX_CURRENT_LIMIT,
    CONF_FULL_CHARGE_TARGET_VOLTAGE,
    CONF_FULL_CHARGE_TRACKING_SOURCE,
    CONF_GRID_SETPOINT_ENTITY,
    CONF_GRID_SETPOINT_SIGN,
    DEFAULT_GRID_SETPOINT_SIGN,
    CONF_HIGH_CELL_VOLTAGE_ENTITY,
    CONF_LOW_CELL_VOLTAGE_ENTITY,
    CONF_CAPACITY_TEST_NOTIFY,
    CONF_MAX_BATTERY_CHARGE_SPEED_KW,
    CONF_NIGHT_LIMIT_ENABLED,
    CONF_NIGHT_CHARGE_SPEED_KW,
    CONF_NIGHT_DISCHARGE_SPEED_KW,
    DEFAULT_NIGHT_LIMIT_ENABLED,
    DEFAULT_NIGHT_CHARGE_SPEED_KW,
    DEFAULT_NIGHT_DISCHARGE_SPEED_KW,
    CONF_MAX_BATTERY_DISCHARGE_SPEED_KW,
    CONF_CHARGE_EFFICIENCY_PERCENT,
    CONF_DISCHARGE_EFFICIENCY_PERCENT,
    CONF_MAX_SOC_PERCENT,
    CONF_MIN_SOC_PERCENT,
    CONF_NAME,
    CONF_PRICE_ENTITY,
    CONF_SOLAR_FORECAST_ENTITIES,
    CONF_USAGE_CONSUMPTION_ENTITIES,
    CONF_USAGE_LOOKBACK_WEEKS,
    CONF_USAGE_SOURCE,
    CONF_VOLTAGE_DIFF_ENTITY,
    DEFAULT_BATTERY_CAPACITY_KWH,
    DEFAULT_CHARGE_SPEED_KW,
    DEFAULT_DISCHARGE_SPEED_KW,
    DEFAULT_ENABLE_FULL_CHARGE_PLAN,
    DEFAULT_ENABLE_NEGATIVE_PRICE_PLAN,
    DEFAULT_ENABLE_SPIKE_PLAN,
    DEFAULT_FULL_CHARGE_TARGET_VOLTAGE,
    DEFAULT_FULL_CHARGE_TRACKING_SOURCE,
    DEFAULT_MAX_BATTERY_CHARGE_SPEED_KW,
    DEFAULT_MAX_BATTERY_DISCHARGE_SPEED_KW,
    DEFAULT_CHARGE_EFFICIENCY_PERCENT,
    DEFAULT_DISCHARGE_EFFICIENCY_PERCENT,
    DEFAULT_MAX_SOC_PERCENT,
    DEFAULT_MIN_SOC_PERCENT,
    DEFAULT_NAME,
    DEFAULT_USAGE_LOOKBACK_WEEKS,
    DEFAULT_USAGE_SOURCE,
    DOMAIN,
    FULL_CHARGE_TRACKING_EXTERNAL_SENSOR,
    FULL_CHARGE_TRACKING_INTERNAL,
    USAGE_SOURCE_ENERGY_DASHBOARD,
    SUPPORTED_USAGE_SOURCES,
    USAGE_SOURCE_LABELS,
)
from .control import SIGN_CHARGE_POSITIVE, SIGN_DISCHARGE_POSITIVE, UNIT_KW, UNIT_W
from .problems import POWER_KEYS, wrong_unit
from .energy_source import async_get_energy_prefs
from .price_source import SOURCE_JEROEN, SOURCE_MAIN, SOURCE_NONE
from .price_source import chosen as price_source_chosen
from .usage_forecast import energy_prefs_to_sources

def _usage_source_options() -> list[selector.SelectOptionDict]:
    return [
        selector.SelectOptionDict(value=value, label=USAGE_SOURCE_LABELS[value]) for value in SUPPORTED_USAGE_SOURCES
    ]


# As of 2026.12.20 the price source: jeroen.nl by default at setup. The values
# "none" and "jeroen" are what they were as a price forecast.
PRICE_FORECAST_OPTIONS = [
    selector.SelectOptionDict(value=SOURCE_MAIN, label="jeroen.nl - a price sensor is optional, as a backup"),
    selector.SelectOptionDict(value=SOURCE_JEROEN, label="Price sensor - with the price forecast and a backup of jeroen.nl"),
    selector.SelectOptionDict(value=SOURCE_NONE, label="Price sensor only"),
]


def _default_price_source(country: str | None) -> str:
    """At setup: jeroen.nl has the prices of the Dutch market only."""
    return SOURCE_MAIN if country in (None, "", "NL") else SOURCE_NONE


PRICE_INCL_OPTIONS = [
    selector.SelectOptionDict(value="none", label="No - the prices as the source gives them (default)"),
    selector.SelectOptionDict(value="manual", label="Enter the energy tax, purchase fee and VAT myself"),
    selector.SelectOptionDict(value="sensor", label="Learn it from my supplier's price sensor (incl. taxes)"),
]


CONTROL_MODE_OPTIONS = [
    selector.SelectOptionDict(
        value=CONTROL_MODE_OFF, label="Status sensor only - my own automation controls the battery (default)"
    ),
    selector.SelectOptionDict(value=CONTROL_MODE_NUMBER, label="Set a number / input_number entity"),
]

CONTROL_UNIT_OPTIONS = [
    selector.SelectOptionDict(value=UNIT_W, label="W"),
    selector.SelectOptionDict(value=UNIT_KW, label="kW"),
]

BATTERY_POWER_SIGN_OPTIONS = [
    selector.SelectOptionDict(value=BATTERY_POWER_CHARGE_POSITIVE, label="Positive = the battery charges, negative = it discharges"),
    selector.SelectOptionDict(value=BATTERY_POWER_DISCHARGE_POSITIVE, label="Positive = the battery discharges, negative = it charges"),
]

GRID_POWER_SIGN_OPTIONS = [
    selector.SelectOptionDict(value=GRID_POWER_IMPORT_POSITIVE, label="Positive = from the grid, negative = to the grid"),
    selector.SelectOptionDict(value=GRID_POWER_EXPORT_POSITIVE, label="Positive = to the grid, negative = from the grid"),
]


CONTROL_SIGN_OPTIONS = [
    selector.SelectOptionDict(
        value=SIGN_CHARGE_POSITIVE,
        label="Positive = import from the grid (battery charges), negative = export",
    ),
    selector.SelectOptionDict(
        value=SIGN_DISCHARGE_POSITIVE,
        label="Positive = export to the grid (battery discharges), negative = import",
    ),
]

CONTROL_TARGET_DOMAINS = {
    CONTROL_MODE_NUMBER: ["number", "input_number"],
}

FULL_CHARGE_TRACKING_SOURCE_OPTIONS = [
    selector.SelectOptionDict(value=FULL_CHARGE_TRACKING_INTERNAL, label="Track internally (default)"),
    selector.SelectOptionDict(
        value=FULL_CHARGE_TRACKING_EXTERNAL_SENSOR, label="Use an external \"days since full charge\" sensor"
    ),
]


def _not_power(hass: HomeAssistant, chosen: dict[str, Any]) -> dict[str, str]:
    """An error under each field that asks for a power sensor and got one that
    measures something else (as of 2026.12.43)."""
    return {key: "not_power" for key in POWER_KEYS if key in chosen and wrong_unit(hass, chosen[key])}


def _optional_entity_selector(domain: str | list[str] = "sensor") -> vol.Maybe:
    """An EntitySelector for a field that may be genuinely left unset
    (grid/inverter setpoint, cell voltage differential and its low/high-cell
    alternative, battery charge/discharge energy entities).

    Home Assistant's EntitySelector.__call__ validates whatever value it's
    given by calling cv.entity_id_or_uuid(value) unconditionally - it has
    no special case for None. voluptuous substitutes AND VALIDATES a
    vol.Optional's default whenever the key is missing from the submitted
    data (confirmed directly against voluptuous 0.15), so a plain
    `default=None` (the v0.1.4 fix) only ever addressed the cosmetic
    pre-fill display - submitting the form with the field actually left
    blank still fails validation every time, with "Entity None is neither
    a valid entity ID nor a valid UUID".

    vol.Maybe(x) (== vol.Any(None, x)) fixes this at the validator level:
    it accepts a literal None outright before ever reaching the entity
    validator, for both a substituted default and a value explicitly
    cleared to None. It's also not a hack around Home Assistant's own
    tooling - voluptuous_serialize (which HA uses to describe this schema
    to the frontend) specifically recognizes exactly this
    `vol.Any(None, selector)` shape, unwraps it, and still renders the
    proper entity-picker widget (with allow_none set), confirmed by
    reading voluptuous_serialize 2.7.0's convert() directly.
    """
    return vol.Maybe(selector.EntitySelector(selector.EntitySelectorConfig(domain=domain)))


def _number(minimum: float, maximum: float, step: float, unit: str) -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(min=minimum, max=maximum, step=step, unit_of_measurement=unit)
    )


def _sensors_schema(defaults: dict[str, Any], include_name: bool) -> vol.Schema:
    """Page 1 - the sensors ESS Manager reads, which usage source to use, and
    whether to enable full-charge balancing (its own sensors get their own
    page next, only when it's switched on). The name is only asked at setup.
    The grid/inverter setpoint readback is on the control pages (as of
    2026.11.42), next to the choice it belongs to.
    """
    fields: dict[Any, Any] = {}
    if include_name:
        fields[vol.Required(CONF_NAME, default=defaults.get(CONF_NAME, DEFAULT_NAME))] = str
    current_source = defaults.get(CONF_USAGE_SOURCE)
    if current_source not in SUPPORTED_USAGE_SOURCES:
        current_source = None  # e.g. a removed source the v2 migration couldn't switch
    fields.update(
        {
            vol.Required(CONF_BATTERY_SOC_ENTITY, default=defaults.get(CONF_BATTERY_SOC_ENTITY)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor")
            ),
            vol.Required(
                CONF_PRICE_FORECAST, default=defaults.get(CONF_PRICE_FORECAST) or SOURCE_NONE
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(options=PRICE_FORECAST_OPTIONS, mode=selector.SelectSelectorMode.LIST)
            ),
            # required unless jeroen.nl is the source (_sensors_errors)
            vol.Optional(CONF_PRICE_ENTITY, default=defaults.get(CONF_PRICE_ENTITY)): _optional_entity_selector(),
            vol.Required(
                CONF_PRICE_INCL_MODE, default=defaults.get(CONF_PRICE_INCL_MODE) or "none"
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(options=PRICE_INCL_OPTIONS, mode=selector.SelectSelectorMode.LIST)
            ),
            vol.Required(
                CONF_SOLAR_FORECAST_ENTITIES, default=defaults.get(CONF_SOLAR_FORECAST_ENTITIES, [])
            ): selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor", multiple=True)),
            vol.Required(
                CONF_USAGE_SOURCE, default=current_source or DEFAULT_USAGE_SOURCE
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=_usage_source_options(), mode=selector.SelectSelectorMode.LIST
                )
            ),
            vol.Required(
                CONF_ENABLE_FULL_CHARGE_PLAN,
                default=defaults.get(CONF_ENABLE_FULL_CHARGE_PLAN, DEFAULT_ENABLE_FULL_CHARGE_PLAN),
            ): selector.BooleanSelector(),
        }
    )
    return vol.Schema(fields)


def _money_per_kwh() -> selector.NumberSelector:
    """An amount per kWh to 5 decimals (a box: a slider can't take that)."""
    return selector.NumberSelector(selector.NumberSelectorConfig(
        min=0, max=1, step="any", unit_of_measurement="€/kWh", mode=selector.NumberSelectorMode.BOX))


def _price_incl_schema(defaults: dict[str, Any], mode: str) -> vol.Schema:
    """Prices including taxes (as of 2026.10.44): the supplier's sensor, or
    the three amounts from the energy bill."""
    if mode == "sensor":
        return vol.Schema({
            vol.Optional(CONF_PRICE_INCL_ENTITY, default=defaults.get(CONF_PRICE_INCL_ENTITY)): _optional_entity_selector(),
        })
    return vol.Schema({
        vol.Required(CONF_PRICE_ENERGY_TAX, default=defaults.get(CONF_PRICE_ENERGY_TAX, 0.0)): _money_per_kwh(),
        vol.Required(CONF_PRICE_PURCHASE_FEE, default=defaults.get(CONF_PRICE_PURCHASE_FEE, 0.0)): _money_per_kwh(),
        vol.Required(
            CONF_PRICE_VAT_PERCENT, default=defaults.get(CONF_PRICE_VAT_PERCENT, DEFAULT_PRICE_VAT_PERCENT)
        ): _number(0, 50, 0.1, "%"),
    })


def _full_charge_schema(
    defaults: dict[str, Any], include_target_voltage: bool, notify_options: Optional[list] = None
) -> vol.Schema:
    """Only shown when full-charge balancing is switched on. The target
    voltage is only asked at setup: it then becomes an adjustable number
    entity, so in Configure it's changed there instead.
    """
    fields: dict[Any, Any] = {
        vol.Optional(
            CONF_VOLTAGE_DIFF_ENTITY, default=defaults.get(CONF_VOLTAGE_DIFF_ENTITY)
        ): _optional_entity_selector(),
        vol.Optional(
            CONF_LOW_CELL_VOLTAGE_ENTITY, default=defaults.get(CONF_LOW_CELL_VOLTAGE_ENTITY)
        ): _optional_entity_selector(),
        vol.Optional(
            CONF_HIGH_CELL_VOLTAGE_ENTITY, default=defaults.get(CONF_HIGH_CELL_VOLTAGE_ENTITY)
        ): _optional_entity_selector(),
        # (as of 2026.12.25) the yearly capacity test works with the lowest
        # cell voltage above; its messages go to these phones
        vol.Optional(
            CONF_CAPACITY_TEST_NOTIFY, default=list(defaults.get(CONF_CAPACITY_TEST_NOTIFY) or [])
        ): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=notify_options or [], multiple=True, custom_value=True,
                mode=selector.SelectSelectorMode.DROPDOWN,
            )
        ),
        # Optional at the schema level but required at submit time on this
        # page (battery_voltage_entity_required) - an empty required
        # entity field can't be expressed cleanly in voluptuous, see
        # _optional_entity_selector.
        vol.Optional(
            CONF_BATTERY_VOLTAGE_ENTITY, default=defaults.get(CONF_BATTERY_VOLTAGE_ENTITY)
        ): _optional_entity_selector(),
        vol.Required(
            CONF_FULL_CHARGE_TRACKING_SOURCE,
            default=defaults.get(CONF_FULL_CHARGE_TRACKING_SOURCE, DEFAULT_FULL_CHARGE_TRACKING_SOURCE),
        ): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=FULL_CHARGE_TRACKING_SOURCE_OPTIONS, mode=selector.SelectSelectorMode.LIST
            )
        ),
        # Required at submit time only with the external-sensor tracking
        # option (days_since_full_charge_entity_required).
        vol.Optional(
            CONF_DAYS_SINCE_FULL_CHARGE_ENTITY, default=defaults.get(CONF_DAYS_SINCE_FULL_CHARGE_ENTITY)
        ): _optional_entity_selector(),
    }
    if include_target_voltage:
        fields[
            vol.Required(
                CONF_FULL_CHARGE_TARGET_VOLTAGE,
                default=defaults.get(CONF_FULL_CHARGE_TARGET_VOLTAGE, DEFAULT_FULL_CHARGE_TARGET_VOLTAGE),
            )
        ] = _number(0, 1000, 0.1, "V")
    return vol.Schema(fields)


def _system_schema(defaults: dict[str, Any], seed_values: bool) -> vol.Schema:
    """Page 2 - the battery/system. At setup (seed_values=True) this includes
    the values that then become adjustable `number` entities (capacity,
    normal speeds, min/max SOC); in Configure those are adjusted on the
    number entities instead, so only the max battery speeds (a fixed
    hardware property with no number entity) are asked there.
    """
    fields: dict[Any, Any] = {}
    if seed_values:
        fields.update(
            {
                vol.Required(
                    CONF_BATTERY_CAPACITY_KWH,
                    default=defaults.get(CONF_BATTERY_CAPACITY_KWH, DEFAULT_BATTERY_CAPACITY_KWH),
                ): _number(0.5, 400, 0.5, "kWh"),
                vol.Required(
                    CONF_CHARGE_SPEED_KW, default=defaults.get(CONF_CHARGE_SPEED_KW, DEFAULT_CHARGE_SPEED_KW)
                ): _number(0.1, 100, 0.1, "kW"),
                vol.Required(
                    CONF_DISCHARGE_SPEED_KW, default=defaults.get(CONF_DISCHARGE_SPEED_KW, DEFAULT_DISCHARGE_SPEED_KW)
                ): _number(0.1, 100, 0.1, "kW"),
            }
        )
    fields.update(
        {
            vol.Required(
                CONF_MAX_BATTERY_CHARGE_SPEED_KW,
                default=defaults.get(CONF_MAX_BATTERY_CHARGE_SPEED_KW, DEFAULT_MAX_BATTERY_CHARGE_SPEED_KW),
            ): _number(0.1, 200, 0.1, "kW"),
            vol.Required(
                CONF_MAX_BATTERY_DISCHARGE_SPEED_KW,
                default=defaults.get(CONF_MAX_BATTERY_DISCHARGE_SPEED_KW, DEFAULT_MAX_BATTERY_DISCHARGE_SPEED_KW),
            ): _number(0.1, 200, 0.1, "kW"),
            vol.Required(
                CONF_CHARGE_EFFICIENCY_PERCENT,
                default=defaults.get(CONF_CHARGE_EFFICIENCY_PERCENT, DEFAULT_CHARGE_EFFICIENCY_PERCENT),
            ): _number(50, 100, 0.5, "%"),
            vol.Required(
                CONF_DISCHARGE_EFFICIENCY_PERCENT,
                default=defaults.get(CONF_DISCHARGE_EFFICIENCY_PERCENT, DEFAULT_DISCHARGE_EFFICIENCY_PERCENT),
            ): _number(50, 100, 0.5, "%"),
            # as of 2026.10.18: its two speeds on the next page
            vol.Required(
                CONF_NIGHT_LIMIT_ENABLED, default=defaults.get(CONF_NIGHT_LIMIT_ENABLED, DEFAULT_NIGHT_LIMIT_ENABLED)
            ): selector.BooleanSelector(),
            # the battery's measured power (as of 2026.10.41): for the house
            # from the grid and for solar export, which keep the battery at
            # a set power with the grid setpoint
            vol.Optional(CONF_BATTERY_POWER_ENTITY, default=defaults.get(CONF_BATTERY_POWER_ENTITY)): _optional_entity_selector(),
            vol.Required(
                CONF_BATTERY_POWER_SIGN, default=defaults.get(CONF_BATTERY_POWER_SIGN) or BATTERY_POWER_CHARGE_POSITIVE
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(options=BATTERY_POWER_SIGN_OPTIONS, mode=selector.SelectSelectorMode.LIST)
            ),
            # (as of 2026.12.24.1) the total grid power: only to check whether the
            # inverter follows the setpoint
            vol.Optional(CONF_GRID_POWER_ENTITY, default=defaults.get(CONF_GRID_POWER_ENTITY)): _optional_entity_selector(),
            vol.Required(
                CONF_GRID_POWER_SIGN, default=defaults.get(CONF_GRID_POWER_SIGN) or GRID_POWER_IMPORT_POSITIVE
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(options=GRID_POWER_SIGN_OPTIONS, mode=selector.SelectSelectorMode.LIST)
            ),
            # (as of 2026.12.24.4) the inverters' own meters, one per inverter / phase:
            # only to measure their efficiency
            vol.Optional(
                CONF_INVERTER_AC_IN_ENTITIES, default=list(defaults.get(CONF_INVERTER_AC_IN_ENTITIES) or [])
            ): selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor", multiple=True)),
            vol.Optional(
                CONF_INVERTER_AC_OUT_ENTITIES, default=list(defaults.get(CONF_INVERTER_AC_OUT_ENTITIES) or [])
            ): selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor", multiple=True)),
            vol.Required(
                CONF_INVERTER_DC_SOLAR, default=bool(defaults.get(CONF_INVERTER_DC_SOLAR, False))
            ): selector.BooleanSelector(),
        }
    )
    if seed_values:
        fields.update(
            {
                vol.Required(
                    CONF_MIN_SOC_PERCENT, default=defaults.get(CONF_MIN_SOC_PERCENT, DEFAULT_MIN_SOC_PERCENT)
                ): _number(0, 100, 1, "%"),
                vol.Required(
                    CONF_MAX_SOC_PERCENT, default=defaults.get(CONF_MAX_SOC_PERCENT, DEFAULT_MAX_SOC_PERCENT)
                ): _number(50, 150, 1, "%"),
            }
        )
    return vol.Schema(fields)


def _night_limit_schema(defaults: dict[str, Any]) -> vol.Schema:
    """The night limit's speeds (as of 2026.10.18) - between 22:00 and 07:00
    they replace every other charge/discharge speed."""
    return vol.Schema(
        {
            vol.Required(
                CONF_NIGHT_CHARGE_SPEED_KW, default=defaults.get(CONF_NIGHT_CHARGE_SPEED_KW, DEFAULT_NIGHT_CHARGE_SPEED_KW)
            ): _number(0, 100, 0.1, "kW"),
            vol.Required(
                CONF_NIGHT_DISCHARGE_SPEED_KW,
                default=defaults.get(CONF_NIGHT_DISCHARGE_SPEED_KW, DEFAULT_NIGHT_DISCHARGE_SPEED_KW),
            ): _number(0.1, 100, 0.1, "kW"),
        }
    )


def _plans_schema(defaults: dict[str, Any]) -> vol.Schema:
    """Page 3 - the two optional price plans (explained in the page text)."""
    return vol.Schema(
        {
            vol.Required(
                CONF_ENABLE_NEGATIVE_PRICE_PLAN,
                default=defaults.get(CONF_ENABLE_NEGATIVE_PRICE_PLAN, DEFAULT_ENABLE_NEGATIVE_PRICE_PLAN),
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_ENABLE_SPIKE_PLAN, default=defaults.get(CONF_ENABLE_SPIKE_PLAN, DEFAULT_ENABLE_SPIKE_PLAN)
            ): selector.BooleanSelector(),
            # the house from the grid at low prices (as of 2026.10.41) - its page follows
            vol.Required(
                CONF_ENABLE_GRID_USE_PLAN,
                default=defaults.get(CONF_ENABLE_GRID_USE_PLAN, DEFAULT_ENABLE_GRID_USE_PLAN),
            ): selector.BooleanSelector(),
            # the electric car (as of 2026.10.11) - its own pages follow
            vol.Required(CONF_EV_ENABLED, default=defaults.get(CONF_EV_ENABLED, DEFAULT_EV_ENABLED)): selector.BooleanSelector(),
            # the heat pump model (as of 2026.10.16) - its own pages follow
            vol.Required(CONF_HP_ENABLED, default=defaults.get(CONF_HP_ENABLED, DEFAULT_HP_ENABLED)): selector.BooleanSelector(),
        }
    )


def _grid_use_schema(defaults: dict[str, Any]) -> vol.Schema:
    """The house from the grid at low prices (as of 2026.10.41): the
    battery's power, measured, and its direction."""
    return vol.Schema(
        {
            vol.Optional(CONF_BATTERY_POWER_ENTITY, default=defaults.get(CONF_BATTERY_POWER_ENTITY)): _optional_entity_selector(),
            vol.Required(
                CONF_BATTERY_POWER_SIGN, default=defaults.get(CONF_BATTERY_POWER_SIGN) or BATTERY_POWER_CHARGE_POSITIVE
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(options=BATTERY_POWER_SIGN_OPTIONS, mode=selector.SelectSelectorMode.LIST)
            ),
        }
    )


HP_METER_OPTIONS = [
    selector.SelectOptionDict(value=HP_METER_SEPARATE, label="Separate sensors per mode (heating, cooling, hot water)"),
    selector.SelectOptionDict(value=HP_METER_TOTAL, label="One total sensor for the whole heat pump"),
    selector.SelectOptionDict(value=HP_METER_NONE, label="No own metering (only the total household usage)"),
]


def _hp_meter_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_HP_METER, default=defaults.get(CONF_HP_METER, DEFAULT_HP_METER)): selector.SelectSelector(
                selector.SelectSelectorConfig(options=HP_METER_OPTIONS, mode=selector.SelectSelectorMode.LIST)
            ),
        }
    )


def _hp_schema(defaults: dict[str, Any], meter: str) -> vol.Schema:
    """The heat pump's sensors (as of 2026.10.16): its energy (per the
    metering), the outdoor temperature, the weather forecast, and optional
    wind, wind direction, indoor and wanted temperature."""
    fields: dict[Any, Any] = {}
    multi = selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor", multiple=True))
    if meter == HP_METER_SEPARATE:
        fields[vol.Required(CONF_HP_HEAT_ENTITIES, default=defaults.get(CONF_HP_HEAT_ENTITIES, []))] = multi
        fields[vol.Optional(CONF_HP_COOL_ENTITIES, default=defaults.get(CONF_HP_COOL_ENTITIES, []))] = multi
    elif meter == HP_METER_TOTAL:
        fields[vol.Optional(CONF_HP_TOTAL_ENTITY, default=defaults.get(CONF_HP_TOTAL_ENTITY))] = _optional_entity_selector()
    fields.update(
        {
            vol.Optional(CONF_HP_OUTDOOR_ENTITY, default=defaults.get(CONF_HP_OUTDOOR_ENTITY)): _optional_entity_selector(),
            vol.Optional(CONF_HP_WEATHER_ENTITY, default=defaults.get(CONF_HP_WEATHER_ENTITY)): _optional_entity_selector("weather"),
            vol.Optional(CONF_HP_WIND_ENTITY, default=defaults.get(CONF_HP_WIND_ENTITY)): _optional_entity_selector(),
            vol.Optional(CONF_HP_WIND_DIR_ENTITY, default=defaults.get(CONF_HP_WIND_DIR_ENTITY)): _optional_entity_selector(),
            vol.Optional(CONF_HP_INDOOR_ENTITY, default=defaults.get(CONF_HP_INDOOR_ENTITY)): _optional_entity_selector(),
            vol.Optional(CONF_HP_SETPOINT_ENTITY, default=defaults.get(CONF_HP_SETPOINT_ENTITY)): _optional_entity_selector(
                ["climate", "sensor", "number", "input_number"]
            ),
            # as of 2026.10.17
            vol.Optional(CONF_HP_COP_ENTITY, default=defaults.get(CONF_HP_COP_ENTITY)): _optional_entity_selector(),
        }
    )
    if meter == HP_METER_SEPARATE:
        # as of 2026.11.10: the heat meter (heating + hot water) and all of the heat pump's electricity
        fields[vol.Optional(CONF_HP_THERMAL_ENTITY, default=defaults.get(CONF_HP_THERMAL_ENTITY))] = _optional_entity_selector()
        fields[vol.Optional(CONF_HP_ELECTRIC_TOTAL_ENTITY, default=defaults.get(CONF_HP_ELECTRIC_TOTAL_ENTITY))] = _optional_entity_selector()
    fields.update(
        {
            vol.Optional(
                CONF_HP_HOURLY_ENABLED, default=defaults.get(CONF_HP_HOURLY_ENABLED, DEFAULT_HP_HOURLY_ENABLED)
            ): selector.BooleanSelector(),
            vol.Optional(
                CONF_HP_BUFFER_ENABLED, default=defaults.get(CONF_HP_BUFFER_ENABLED, DEFAULT_HP_BUFFER_ENABLED)
            ): selector.BooleanSelector(),
            # as of 2026.10.23 - its own page follows
            vol.Optional(
                CONF_FLOOR_ENABLED, default=defaults.get(CONF_FLOOR_ENABLED, DEFAULT_FLOOR_ENABLED)
            ): selector.BooleanSelector(),
        }
    )
    return vol.Schema(fields)


def _floor_schema(defaults: dict[str, Any]) -> vol.Schema:
    """Floor control's entities (as of 2026.10.23)."""
    req = lambda key, _unused: vol.Required(key, default=defaults.get(key)) if defaults.get(key) else vol.Required(key)  # noqa: E731
    return vol.Schema(
        {
            req(CONF_FLOOR_SETPOINT_ENTITY, None): selector.EntitySelector(selector.EntitySelectorConfig(domain=["number", "input_number"])),
            req(CONF_FLOOR_DEMAND_ENTITY, None): selector.EntitySelector(selector.EntitySelectorConfig(domain=["switch", "input_boolean"])),
            req(CONF_FLOOR_HELPER_ENTITY, None): selector.EntitySelector(selector.EntitySelectorConfig(domain=["input_boolean", "switch"])),
            req(CONF_FLOOR_SUPPLY_ENTITY, None): selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor")),
            req(CONF_FLOOR_RETURN_ENTITY, None): selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor")),
            req(CONF_FLOOR_PUMP_ENTITY, None): selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor")),
            req(CONF_FLOOR_POWER_ENTITY, None): selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor")),
            vol.Optional(CONF_FLOOR_SLAB_ENTITY, default=defaults.get(CONF_FLOOR_SLAB_ENTITY)): _optional_entity_selector(),
            # as of 2026.11.13: the Qube as a device - its status and three-way valve
            vol.Optional(CONF_FLOOR_QUBE_DEVICE, default=defaults.get(CONF_FLOOR_QUBE_DEVICE)): vol.Maybe(
                selector.DeviceSelector(selector.DeviceSelectorConfig(integration=QUBE_DOMAIN))
            ),
            vol.Optional(CONF_FLOOR_COOL_SWITCH_ENTITY, default=defaults.get(CONF_FLOOR_COOL_SWITCH_ENTITY)): _optional_entity_selector(
                ["switch", "input_boolean", "binary_sensor"]
            ),
            vol.Optional(CONF_FLOOR_COOL_CLIMATE_ENTITY, default=defaults.get(CONF_FLOOR_COOL_CLIMATE_ENTITY)): _optional_entity_selector("climate"),
        }
    )


EV_PHASE_OPTIONS = [
    selector.SelectOptionDict(value="1", label="1 phase"),
    selector.SelectOptionDict(value="3", label="3 phases"),
]

# Fields of the cars page that aren't settings themselves.
EV_CAR_REMOVE = "ev_car_remove"
EV_CAR_NAME = "ev_car_name"
EV_CAR_CAPACITY = "ev_car_capacity_kwh"
EV_CAR_TARGET = "ev_car_target_soc"
EV_CAR_EFFICIENCY = "ev_car_efficiency"   # (as of 2026.10.36)
EV_CAR_EDIT = "ev_car_edit"               # a car to change (as of 2026.10.36)
EV_CAR_ADD_ANOTHER = "ev_car_add_another"


EV_CHARGER_OPTIONS = [
    selector.SelectOptionDict(value=EV_CHARGER_SENSORS, label="Energy and power sensors (forecast only)"),
    selector.SelectOptionDict(value=EV_CHARGER_VICTRON, label="Victron EV charging station (ESS Manager drives it)"),
    selector.SelectOptionDict(value=EV_CHARGER_ZAPPI, label="myenergi zappi (ESS Manager picks its charge mode)"),
]


def victron_charger_entities(hass, device_id: Optional[str]) -> dict[str, str]:
    """The Victron GX entities of an EV charging station device, by role
    (see ev_charger.VICTRON_KEYS) - found by their translation key."""
    from .ev_charger import VICTRON_KEYS

    if not device_id:
        return {}
    by_key = {v: k for k, v in VICTRON_KEYS.items()}
    out: dict[str, str] = {}
    for entry in er.async_entries_for_device(er.async_get(hass), device_id):
        role = by_key.get(entry.translation_key or "")
        if role and not entry.disabled_by:
            out[role] = entry.entity_id
    return out


def _notify_options(hass) -> list[selector.SelectOptionDict]:
    """The Companion app notify services (the ones that can show buttons)."""
    services = sorted(s for s in (hass.services.async_services().get("notify") or {}) if s.startswith("mobile_app_"))
    return [selector.SelectOptionDict(value=s, label=f"notify.{s}") for s in services]


def _ev_schema(defaults: dict[str, Any], notify_options: Optional[list] = None) -> vol.Schema:
    """The car charger (as of 2026.10.11): its energy and power sensors, the
    charging current range and phases, and whether sessions are predicted
    from the history. As of 2026.10.27 the charger can instead be a Victron
    EV charging station (a device of the Victron GX integration) with the
    phones to ask on."""
    current = _number(1, EV_MAX_CURRENT_LIMIT, 1, "A")
    return vol.Schema(
        {
            vol.Required(CONF_EV_CHARGER, default=defaults.get(CONF_EV_CHARGER, DEFAULT_EV_CHARGER)): selector.SelectSelector(
                selector.SelectSelectorConfig(options=EV_CHARGER_OPTIONS, mode=selector.SelectSelectorMode.LIST)
            ),
            vol.Optional(CONF_EV_VICTRON_DEVICE, default=defaults.get(CONF_EV_VICTRON_DEVICE)): vol.Maybe(
                selector.DeviceSelector(selector.DeviceSelectorConfig(integration=VICTRON_GX_DOMAIN))
            ),
            # (as of 2026.11.21) a zappi of the myenergi integration
            vol.Optional(CONF_EV_ZAPPI_DEVICE, default=defaults.get(CONF_EV_ZAPPI_DEVICE)): vol.Maybe(
                selector.DeviceSelector(selector.DeviceSelectorConfig(integration=MYENERGI_DOMAIN))
            ),
            vol.Optional(CONF_EV_NOTIFY, default=list(defaults.get(CONF_EV_NOTIFY) or [])): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=notify_options or [], multiple=True, custom_value=True,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional(CONF_EV_ENERGY_ENTITY, default=defaults.get(CONF_EV_ENERGY_ENTITY)): _optional_entity_selector(),
            vol.Optional(CONF_EV_POWER_ENTITY, default=defaults.get(CONF_EV_POWER_ENTITY)): _optional_entity_selector(),
            vol.Required(
                CONF_EV_MIN_CURRENT, default=defaults.get(CONF_EV_MIN_CURRENT, DEFAULT_EV_MIN_CURRENT)
            ): current,
            vol.Required(
                CONF_EV_MAX_CURRENT, default=defaults.get(CONF_EV_MAX_CURRENT, DEFAULT_EV_MAX_CURRENT)
            ): current,
            vol.Required(
                CONF_EV_PHASES, default=str(defaults.get(CONF_EV_PHASES, DEFAULT_EV_PHASES))
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(options=EV_PHASE_OPTIONS, mode=selector.SelectSelectorMode.LIST)
            ),
            vol.Required(CONF_EV_PREDICT, default=defaults.get(CONF_EV_PREDICT, DEFAULT_EV_PREDICT)): selector.BooleanSelector(),
        }
    )


def _ev_cars_schema(cars: list[dict[str, Any]]) -> vol.Schema:
    """Add a car (name, battery, target) and/or remove existing ones; "add
    another" shows the page again."""
    fields: dict[Any, Any] = {}
    if cars:
        options = [selector.SelectOptionDict(value=c["id"], label=c["name"]) for c in cars]
        # change a car (battery, target, charge efficiency - as of 2026.10.36)
        fields[vol.Optional(EV_CAR_EDIT)] = selector.SelectSelector(
            selector.SelectSelectorConfig(options=options, mode=selector.SelectSelectorMode.DROPDOWN)
        )
        fields[vol.Optional(EV_CAR_REMOVE, default=[])] = selector.SelectSelector(
            selector.SelectSelectorConfig(options=options, multiple=True, mode=selector.SelectSelectorMode.LIST)
        )
    fields.update(
        {
            vol.Optional(EV_CAR_NAME): selector.TextSelector(),
            vol.Optional(EV_CAR_CAPACITY): _number(1, 250, 0.1, "kWh"),
            vol.Required(EV_CAR_TARGET, default=DEFAULT_EV_TARGET_SOC): _number(10, 100, 1, "%"),
            vol.Required(EV_CAR_EFFICIENCY, default=DEFAULT_EV_CHARGE_EFFICIENCY): _number(50, 100, 1, "%"),
            vol.Required(EV_CAR_ADD_ANOTHER, default=False): selector.BooleanSelector(),
        }
    )
    return vol.Schema(fields)


def _ev_car_edit_schema(car: dict[str, Any]) -> vol.Schema:
    """One car's battery size, target and charge efficiency (as of 2026.10.36)."""
    capacity = car.get("capacity_kwh")
    return vol.Schema(
        {
            vol.Optional(EV_CAR_CAPACITY, description={"suggested_value": capacity} if capacity else None): _number(1, 250, 0.1, "kWh"),
            vol.Required(EV_CAR_TARGET, default=car.get("target_soc") or DEFAULT_EV_TARGET_SOC): _number(10, 100, 1, "%"),
            vol.Required(EV_CAR_EFFICIENCY, default=car.get("efficiency") or DEFAULT_EV_CHARGE_EFFICIENCY): _number(50, 100, 1, "%"),
        }
    )


def _cars_text(cars: list[dict[str, Any]]) -> str:
    if not cars:
        return "(none)"
    lines = []
    for c in cars:
        battery = f"{c['capacity_kwh']:g} kWh, target {c['target_soc']:g}%" if c.get("capacity_kwh") else "no battery size (kWh only)"
        eff = c.get("efficiency") or DEFAULT_EV_CHARGE_EFFICIENCY
        lines.append(f"- {c['name']}: {battery}, charge efficiency {float(eff):g}%")
    return "\n".join(lines)


def _readback_fields(defaults: dict[str, Any], exclude: Optional[str] = None) -> dict[Any, Any]:
    """The grid/inverter setpoint readback and its direction (as of
    2026.11.42 on the control pages): with "Status sensor only" the setpoint
    an own automation writes, with direct control an optional separate
    readback of what the inverter took over. `exclude`: not pre-filled when
    it's the control target itself (that readback is already the default)."""
    current = defaults.get(CONF_GRID_SETPOINT_ENTITY)
    if exclude and current == exclude:
        current = None
    return {
        vol.Optional(CONF_GRID_SETPOINT_ENTITY, default=current): _optional_entity_selector(
            ["sensor", "number", "input_number"]
        ),
        vol.Required(
            CONF_GRID_SETPOINT_SIGN,
            default=defaults.get(CONF_GRID_SETPOINT_SIGN) or DEFAULT_GRID_SETPOINT_SIGN,
        ): selector.SelectSelector(
            selector.SelectSelectorConfig(options=CONTROL_SIGN_OPTIONS, mode=selector.SelectSelectorMode.LIST)
        ),
    }


def _control_schema(defaults: dict[str, Any]) -> vol.Schema:
    """Page 4 - whether ESS Manager sends the setpoint itself (explained in
    the page text). Off ("Status sensor only") is the default. Below it the
    setpoint the own automation writes and its direction - only used with
    "Status sensor only" (with direct control the next page asks)."""
    current_mode = defaults.get(CONF_CONTROL_MODE)
    if current_mode not in (CONTROL_MODE_OFF, CONTROL_MODE_NUMBER):
        current_mode = DEFAULT_CONTROL_MODE  # e.g. the removed v0.2.14 "script" mode
    return vol.Schema(
        {
            vol.Required(CONF_CONTROL_MODE, default=current_mode): selector.SelectSelector(
                selector.SelectSelectorConfig(options=CONTROL_MODE_OPTIONS, mode=selector.SelectSelectorMode.LIST)
            ),
            **_readback_fields(defaults),
        }
    )


def _control_target_schema(defaults: dict[str, Any], mode: str) -> vol.Schema:
    """Only when direct control is chosen: the number/input_number entity to
    send the setpoint to, and its unit/sign convention, and an optional
    separate readback. The previous target is only pre-filled if it's still
    a number/input_number entity."""
    domains = CONTROL_TARGET_DOMAINS[mode]
    current_target = defaults.get(CONF_CONTROL_TARGET_ENTITY)
    if current_target and current_target.split(".", 1)[0] in domains:
        target_key = vol.Required(CONF_CONTROL_TARGET_ENTITY, default=current_target)
    else:
        target_key = vol.Required(CONF_CONTROL_TARGET_ENTITY)
    return vol.Schema(
        {
            target_key: selector.EntitySelector(selector.EntitySelectorConfig(domain=domains)),
            vol.Required(
                CONF_CONTROL_UNIT, default=defaults.get(CONF_CONTROL_UNIT) or DEFAULT_CONTROL_UNIT
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(options=CONTROL_UNIT_OPTIONS, mode=selector.SelectSelectorMode.LIST)
            ),
            vol.Required(
                CONF_CONTROL_SIGN, default=defaults.get(CONF_CONTROL_SIGN) or DEFAULT_CONTROL_SIGN
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(options=CONTROL_SIGN_OPTIONS, mode=selector.SelectSelectorMode.LIST)
            ),
            vol.Required(
                CONF_CONTROL_IDLE_VALUE,
                default=defaults.get(CONF_CONTROL_IDLE_VALUE, DEFAULT_CONTROL_IDLE_VALUE),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=-100000, max=100000, step="any", mode=selector.NumberSelectorMode.BOX
                )
            ),
            # (as of 2026.11.42) an optional separate readback - empty: the target itself
            **_readback_fields(defaults, exclude=current_target),
        }
    )


def _usage_consumption_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(
                CONF_USAGE_CONSUMPTION_ENTITIES, default=defaults.get(CONF_USAGE_CONSUMPTION_ENTITIES, [])
            ): selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor", multiple=True)),
            vol.Required(
                CONF_USAGE_LOOKBACK_WEEKS, default=defaults.get(CONF_USAGE_LOOKBACK_WEEKS, DEFAULT_USAGE_LOOKBACK_WEEKS)
            ): selector.NumberSelector(selector.NumberSelectorConfig(min=1, max=12, step=1, unit_of_measurement="weeks")),
        }
    )


def _usage_energy_dashboard_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(
                CONF_USAGE_LOOKBACK_WEEKS, default=defaults.get(CONF_USAGE_LOOKBACK_WEEKS, DEFAULT_USAGE_LOOKBACK_WEEKS)
            ): selector.NumberSelector(selector.NumberSelectorConfig(min=1, max=12, step=1, unit_of_measurement="weeks")),
        }
    )


async def _async_detect_energy_dashboard(hass) -> tuple[dict[str, list[str]], str]:
    """What the Energy dashboard currently has configured, plus a
    human-readable summary for the setup form's description - so the user
    can see exactly which statistics will be used before confirming.
    """
    sources = energy_prefs_to_sources(await async_get_energy_prefs(hass))
    labels = (
        ("import", "Grid import"),
        ("export", "Grid export"),
        ("solar", "Solar production"),
        ("battery_discharge", "Battery discharge"),
        ("battery_charge", "Battery charge"),
    )
    lines = [f"- {label}: {', '.join(sources[key]) if sources[key] else '(none)'}" for key, label in labels]
    return sources, "\n".join(lines)


def _clean(data: dict[str, Any]) -> dict[str, Any]:
    """Blank optional entity-selector strings become None rather than ''."""
    data = dict(data)
    for key in (
        CONF_GRID_SETPOINT_ENTITY,
            CONF_VOLTAGE_DIFF_ENTITY,
        CONF_LOW_CELL_VOLTAGE_ENTITY,
        CONF_HIGH_CELL_VOLTAGE_ENTITY,
        CONF_BATTERY_VOLTAGE_ENTITY,
        CONF_DAYS_SINCE_FULL_CHARGE_ENTITY,
        CONF_EV_ENERGY_ENTITY,
        CONF_EV_POWER_ENTITY,
        CONF_BATTERY_POWER_ENTITY,
        CONF_GRID_POWER_ENTITY,
        CONF_PRICE_ENTITY,
        CONF_PRICE_INCL_ENTITY,
        CONF_HP_TOTAL_ENTITY,
        CONF_HP_OUTDOOR_ENTITY,
        CONF_HP_WEATHER_ENTITY,
        CONF_HP_WIND_ENTITY,
        CONF_HP_WIND_DIR_ENTITY,
        CONF_HP_INDOOR_ENTITY,
        CONF_HP_SETPOINT_ENTITY,
        CONF_HP_COP_ENTITY,
        CONF_HP_THERMAL_ENTITY,
        CONF_HP_ELECTRIC_TOTAL_ENTITY,
        CONF_FLOOR_SLAB_ENTITY,
        CONF_FLOOR_COOL_SWITCH_ENTITY,
        CONF_FLOOR_COOL_CLIMATE_ENTITY,
    ):
        if key in data and not data.get(key):
            data[key] = None
    return data


class _EssManagerSteps:
    """The pages shared by setup and Configure, in order:

      1. `user` (setup) / `init` (Configure) - sensors, usage source, and the
         full-charge balancing switch
      2. the usage-source page for the chosen source (`usage_energy_dashboard`
         / `usage_consumption`)
      3. `full_charge` - only when full-charge balancing is switched on
      4. `system` - battery/system values
      5. `plans` - the negative-price and spike plan switches, explained,
         and the electric car switch
      5a. `ev` and `ev_cars` - only with the electric car: the charger, and
         the cars (as of 2026.10.11)
      5b. `hp_meter` and `hp` - only with the heat pump model: its metering,
         and its sensors and weather forecast (as of 2026.10.16)
      6. `control` - whether ESS Manager sends the setpoint itself; with
         "Status sensor only" also the setpoint the own automation writes
      7. `control_target` - only when it does: where to, unit, sign, idle,
         and an optional separate readback

    The flow ends after `control` (Status sensor only) or `control_target`.

    Subclasses provide `_defaults()` (empty at setup, the current settings in
    Configure), `_seed_values` (whether the system page includes the values
    that become number entities) and `_async_finish(data)`.
    """

    _data: dict[str, Any]
    _seed_values: bool

    def _defaults(self) -> dict[str, Any]:
        raise NotImplementedError

    async def _async_finish(self, data: dict[str, Any]):
        raise NotImplementedError

    async def _async_after_sensors(self):
        if self._data.get(CONF_PRICE_INCL_MODE) == "manual":
            return await self.async_step_price_incl()
        if self._data.get(CONF_PRICE_INCL_MODE) == "sensor":
            return await self.async_step_price_incl_sensor()
        return await self._async_after_price_incl()

    async def async_step_price_incl(self, user_input: dict[str, Any] | None = None):
        """Prices including taxes, entered (as of 2026.10.44)."""
        if user_input is not None:
            self._data.update(user_input)
            return await self._async_after_price_incl()
        return self.async_show_form(
            step_id="price_incl", data_schema=_price_incl_schema({**self._defaults(), **self._data}, "manual"))

    async def async_step_price_incl_sensor(self, user_input: dict[str, Any] | None = None):
        """Prices including taxes, learned from a supplier sensor (2026.10.44)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data = _clean(user_input)
            if not data.get(CONF_PRICE_INCL_ENTITY):
                errors = {"base": "price_incl_entity_required"}
            else:
                self._data.update(data)
                return await self._async_after_price_incl()
        return self.async_show_form(
            step_id="price_incl_sensor", data_schema=_price_incl_schema({**self._defaults(), **self._data}, "sensor"),
            errors=errors)

    async def _async_after_price_incl(self):
        source = self._data[CONF_USAGE_SOURCE]
        if source == USAGE_SOURCE_ENERGY_DASHBOARD:
            return await self.async_step_usage_energy_dashboard()
        return await self.async_step_usage_consumption()

    async def _async_after_usage(self):
        if self._data.get(CONF_ENABLE_FULL_CHARGE_PLAN):
            return await self.async_step_full_charge()
        return await self.async_step_system()

    def _sensors_errors(self, data: dict[str, Any]) -> dict[str, str]:
        if not data.get(CONF_SOLAR_FORECAST_ENTITIES):
            return {"base": "solar_forecast_required"}
        if not data.get(CONF_PRICE_ENTITY) and data.get(CONF_PRICE_FORECAST) != SOURCE_MAIN:
            return {"base": "price_entity_required"}
        return {}

    async def async_step_usage_energy_dashboard(self, user_input: dict[str, Any] | None = None):
        errors: dict[str, str] = {}
        sources, detected = await _async_detect_energy_dashboard(self.hass)
        if user_input is not None:
            if not sources["import"]:
                errors["base"] = "energy_dashboard_not_configured"
            else:
                self._data.update(_clean(user_input))
                return await self._async_after_usage()
        return self.async_show_form(
            step_id="usage_energy_dashboard",
            data_schema=_usage_energy_dashboard_schema(self._defaults()),
            errors=errors,
            description_placeholders={"detected": detected},
        )

    async def async_step_usage_consumption(self, user_input: dict[str, Any] | None = None):
        errors: dict[str, str] = {}
        if user_input is not None:
            cleaned = _clean(user_input)
            if not cleaned.get(CONF_USAGE_CONSUMPTION_ENTITIES):
                errors["base"] = "usage_consumption_entities_required"
            else:
                self._data.update(cleaned)
                return await self._async_after_usage()
        return self.async_show_form(
            step_id="usage_consumption", data_schema=_usage_consumption_schema(self._defaults()), errors=errors
        )

    async def async_step_full_charge(self, user_input: dict[str, Any] | None = None):
        errors: dict[str, str] = {}
        if user_input is not None:
            cleaned = _clean(user_input)
            cleaned[CONF_CAPACITY_TEST_NOTIFY] = [
                s.removeprefix("notify.") for s in (cleaned.get(CONF_CAPACITY_TEST_NOTIFY) or []) if s]
            if not cleaned.get(CONF_BATTERY_VOLTAGE_ENTITY):
                # A core leg of "genuinely balanced" - required whenever the
                # full-charge plan is on.
                errors["base"] = "battery_voltage_entity_required"
            elif (
                cleaned.get(CONF_FULL_CHARGE_TRACKING_SOURCE) == FULL_CHARGE_TRACKING_EXTERNAL_SENSOR
                and not cleaned.get(CONF_DAYS_SINCE_FULL_CHARGE_ENTITY)
            ):
                errors["base"] = "days_since_full_charge_entity_required"
            else:
                self._data.update(cleaned)
                return await self.async_step_system()
        return self.async_show_form(
            step_id="full_charge",
            data_schema=_full_charge_schema(self._defaults(), include_target_voltage=self._seed_values,
                                            notify_options=_notify_options(self.hass)),
            errors=errors,
        )

    async def async_step_system(self, user_input: dict[str, Any] | None = None):
        errors: dict[str, str] = {}
        if user_input is not None:
            cleaned = _clean(user_input)
            # (as of 2026.11.22) the night limit works on the battery itself: its power is needed
            if cleaned.get(CONF_NIGHT_LIMIT_ENABLED) and not cleaned.get(CONF_BATTERY_POWER_ENTITY):
                errors["base"] = "battery_power_required_night"
            elif wrong := _not_power(self.hass, cleaned):
                errors.update(wrong)
            else:
                self._data.update(cleaned)
                if user_input.get(CONF_NIGHT_LIMIT_ENABLED):
                    return await self.async_step_night_limit()
                return await self.async_step_plans()
        return self.async_show_form(
            step_id="system",
            data_schema=_system_schema({**self._defaults(), **(user_input or {})} if errors else self._defaults(),
                                       seed_values=self._seed_values),
            errors=errors,
        )

    async def async_step_night_limit(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            self._data.update(user_input)
            return await self.async_step_plans()
        return self.async_show_form(
            step_id="night_limit", data_schema=_night_limit_schema({**self._defaults(), **self._data})
        )

    async def async_step_plans(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            self._data.update(user_input)
            # the battery's power is on the battery page; asked here only
            # when it's still missing
            if user_input.get(CONF_ENABLE_GRID_USE_PLAN) and not {**self._defaults(), **self._data}.get(CONF_BATTERY_POWER_ENTITY):
                return await self.async_step_grid_use()
            return await self._async_after_grid_use()
        return self.async_show_form(step_id="plans", data_schema=_plans_schema(self._defaults()))

    async def _async_after_grid_use(self):
        if self._data.get(CONF_EV_ENABLED):
            return await self.async_step_ev()
        return await self._async_after_ev()

    async def async_step_grid_use(self, user_input: dict[str, Any] | None = None):
        """The house from the grid at low prices (as of 2026.10.41): the
        battery's measured power, needed to keep the battery at 0."""
        errors: dict[str, str] = {}
        if user_input is not None:
            cleaned = _clean(user_input)
            if not cleaned.get(CONF_BATTERY_POWER_ENTITY):
                errors["base"] = "battery_power_required"
            elif wrong := _not_power(self.hass, cleaned):
                errors.update(wrong)
            else:
                self._data.update(cleaned)
                return await self._async_after_grid_use()
        return self.async_show_form(
            step_id="grid_use", data_schema=_grid_use_schema({**self._defaults(), **self._data}), errors=errors
        )

    async def async_step_ev(self, user_input: dict[str, Any] | None = None):
        errors: dict[str, str] = {}
        if user_input is not None:
            cleaned = _clean(user_input)
            cleaned[CONF_EV_NOTIFY] = [s.removeprefix("notify.") for s in (cleaned.get(CONF_EV_NOTIFY) or []) if s]
            victron = cleaned.get(CONF_EV_CHARGER) == EV_CHARGER_VICTRON
            if victron:
                from .ev_charger import VICTRON_REQUIRED

                found = victron_charger_entities(self.hass, cleaned.get(CONF_EV_VICTRON_DEVICE))
                if not cleaned.get(CONF_EV_VICTRON_DEVICE):
                    errors["base"] = "ev_victron_device_required"
                elif any(k not in found for k in VICTRON_REQUIRED):
                    errors["base"] = "ev_victron_incomplete"
                else:
                    # the history and the live values come from the charger itself
                    cleaned[CONF_EV_ENERGY_ENTITY] = found["energy"]
                    cleaned[CONF_EV_POWER_ENTITY] = found["power"]
            if cleaned.get(CONF_EV_CHARGER) == EV_CHARGER_ZAPPI:
                # (as of 2026.11.21) the zappi's mode and status from its device; the energy
                # and power from the charger's own meter (its sensors below)
                from .coordinator import zappi_entities
                from .ev_charger import ZAPPI_REQUIRED

                found = zappi_entities(self.hass, cleaned.get(CONF_EV_ZAPPI_DEVICE))
                if not cleaned.get(CONF_EV_ZAPPI_DEVICE):
                    errors["base"] = "ev_zappi_device_required"
                elif any(k not in found for k in ZAPPI_REQUIRED):
                    errors["base"] = "ev_zappi_incomplete"
            if errors:
                pass
            elif not cleaned.get(CONF_EV_ENERGY_ENTITY) or not cleaned.get(CONF_EV_POWER_ENTITY):
                errors["base"] = "ev_entities_required"
            elif float(cleaned[CONF_EV_MIN_CURRENT]) > float(cleaned[CONF_EV_MAX_CURRENT]):
                errors["base"] = "ev_current_range"
            elif wrong := _not_power(self.hass, cleaned):
                errors.update(wrong)
            else:
                cleaned[CONF_EV_PHASES] = int(cleaned[CONF_EV_PHASES])
                cleaned[CONF_EV_MIN_CURRENT] = int(cleaned[CONF_EV_MIN_CURRENT])
                cleaned[CONF_EV_MAX_CURRENT] = int(cleaned[CONF_EV_MAX_CURRENT])
                self._data.update(cleaned)
                return await self.async_step_ev_cars()
        return self.async_show_form(
            step_id="ev", data_schema=_ev_schema({**self._defaults(), **self._data}, _notify_options(self.hass)), errors=errors
        )

    async def async_step_ev_cars(self, user_input: dict[str, Any] | None = None):
        cars = [dict(c) for c in self._data.get(CONF_EV_CARS, self._defaults().get(CONF_EV_CARS) or [])]
        errors: dict[str, str] = {}
        if user_input is not None:
            remove = set(user_input.get(EV_CAR_REMOVE) or [])
            cars = [c for c in cars if c["id"] not in remove]
            name = (user_input.get(EV_CAR_NAME) or "").strip()
            if name:
                if any(c["name"].lower() == name.lower() for c in cars):
                    errors["base"] = "ev_car_exists"
                else:
                    capacity = user_input.get(EV_CAR_CAPACITY)
                    cars.append(
                        {
                            "id": uuid.uuid4().hex[:8],
                            "name": name,
                            "capacity_kwh": float(capacity) if capacity else None,
                            "target_soc": float(user_input.get(EV_CAR_TARGET, DEFAULT_EV_TARGET_SOC)),
                            "efficiency": float(user_input.get(EV_CAR_EFFICIENCY, DEFAULT_EV_CHARGE_EFFICIENCY)),
                        }
                    )
            if not errors:
                self._data[CONF_EV_CARS] = cars
                edit = user_input.get(EV_CAR_EDIT)
                if edit and edit not in remove and any(c["id"] == edit for c in cars):
                    self._edit_car = edit
                    return await self.async_step_ev_car_edit()
                if user_input.get(EV_CAR_ADD_ANOTHER):
                    return self.async_show_form(
                        step_id="ev_cars",
                        data_schema=_ev_cars_schema(cars),
                        description_placeholders={"cars": _cars_text(cars)},
                    )
                return await self._async_after_ev()
        return self.async_show_form(
            step_id="ev_cars",
            data_schema=_ev_cars_schema(cars),
            errors=errors,
            description_placeholders={"cars": _cars_text(cars)},
        )

    async def async_step_ev_car_edit(self, user_input: dict[str, Any] | None = None):
        """Change one car (as of 2026.10.36), then back to the cars page."""
        cars = [dict(c) for c in self._data.get(CONF_EV_CARS, self._defaults().get(CONF_EV_CARS) or [])]
        car = next((c for c in cars if c["id"] == getattr(self, "_edit_car", None)), None)
        if car is None:
            return await self.async_step_ev_cars()
        if user_input is not None:
            capacity = user_input.get(EV_CAR_CAPACITY)
            car.update({
                "capacity_kwh": float(capacity) if capacity else None,
                "target_soc": float(user_input.get(EV_CAR_TARGET, DEFAULT_EV_TARGET_SOC)),
                "efficiency": float(user_input.get(EV_CAR_EFFICIENCY, DEFAULT_EV_CHARGE_EFFICIENCY)),
            })
            self._data[CONF_EV_CARS] = cars
            self._edit_car = None
            return self.async_show_form(
                step_id="ev_cars", data_schema=_ev_cars_schema(cars), description_placeholders={"cars": _cars_text(cars)}
            )
        return self.async_show_form(
            step_id="ev_car_edit", data_schema=_ev_car_edit_schema(car), description_placeholders={"car": car["name"]}
        )

    async def _async_after_ev(self):
        if self._data.get(CONF_HP_ENABLED):
            return await self.async_step_hp_meter()
        return await self.async_step_control()

    async def async_step_hp_meter(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            self._data.update(user_input)
            return await self.async_step_hp()
        return self.async_show_form(
            step_id="hp_meter", data_schema=_hp_meter_schema({**self._defaults(), **self._data})
        )

    async def async_step_hp(self, user_input: dict[str, Any] | None = None):
        errors: dict[str, str] = {}
        meter = self._data.get(CONF_HP_METER, DEFAULT_HP_METER)
        if user_input is not None:
            cleaned = _clean(user_input)
            if meter == HP_METER_SEPARATE and not cleaned.get(CONF_HP_HEAT_ENTITIES):
                errors["base"] = "hp_heat_required"
            elif meter == HP_METER_TOTAL and not cleaned.get(CONF_HP_TOTAL_ENTITY):
                errors["base"] = "hp_total_required"
            elif not cleaned.get(CONF_HP_OUTDOOR_ENTITY):
                errors["base"] = "hp_outdoor_required"
            elif not cleaned.get(CONF_HP_WEATHER_ENTITY):
                errors["base"] = "hp_weather_required"
            elif cleaned.get(CONF_FLOOR_ENABLED) and not (cleaned.get(CONF_HP_SETPOINT_ENTITY) or "").startswith("climate."):
                errors["base"] = "floor_needs_thermostat"
            elif cleaned.get(CONF_FLOOR_ENABLED) and not cleaned.get(CONF_HP_HOURLY_ENABLED):
                errors["base"] = "floor_needs_hourly"
            else:
                self._data.update(cleaned)
                if cleaned.get(CONF_FLOOR_ENABLED):
                    return await self.async_step_floor()
                return await self.async_step_control()
        return self.async_show_form(
            step_id="hp", data_schema=_hp_schema({**self._defaults(), **self._data}, meter), errors=errors
        )

    async def async_step_floor(self, user_input: dict[str, Any] | None = None):
        errors: dict[str, str] = {}
        if user_input is not None:
            cleaned = _clean(user_input)
            if not all(cleaned.get(k) for k in FLOOR_REQUIRED):
                errors["base"] = "floor_entities_required"
            elif cleaned.get(CONF_FLOOR_HELPER_ENTITY) == cleaned.get(CONF_FLOOR_DEMAND_ENTITY):
                errors["base"] = "floor_helper_same"
            elif wrong := _not_power(self.hass, cleaned):
                errors.update(wrong)
            else:
                self._data.update(cleaned)
                return await self.async_step_control()
        return self.async_show_form(step_id="floor", data_schema=_floor_schema({**self._defaults(), **self._data}), errors=errors)

    async def async_step_control(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            data = _clean(user_input)
            if data.get(CONF_CONTROL_MODE) in CONTROL_TARGET_DOMAINS:
                # direct control: the readback is asked on the next page
                data.pop(CONF_GRID_SETPOINT_ENTITY, None)
                data.pop(CONF_GRID_SETPOINT_SIGN, None)
                self._data.update(data)
                return await self.async_step_control_target()
            # always stored, also when left empty - an older value must not stay behind unseen
            data[CONF_GRID_SETPOINT_ENTITY] = data.get(CONF_GRID_SETPOINT_ENTITY) or None
            self._data.update(data)
            return await self._async_finish(self._data)
        return self.async_show_form(step_id="control", data_schema=_control_schema(self._defaults()))

    async def async_step_control_target(self, user_input: dict[str, Any] | None = None):
        errors: dict[str, str] = {}
        mode = self._data[CONF_CONTROL_MODE]
        if user_input is not None:
            target = user_input.get(CONF_CONTROL_TARGET_ENTITY) or ""
            if target.split(".", 1)[0] not in CONTROL_TARGET_DOMAINS[mode]:
                errors["base"] = "control_target_wrong_type"
            else:
                data = _clean(user_input)
                # empty or the target itself: the target's own value is the readback
                if data.get(CONF_GRID_SETPOINT_ENTITY) in (None, "", target):
                    data[CONF_GRID_SETPOINT_ENTITY] = None
                self._data.update(data)
                return await self._async_finish(self._data)
        return self.async_show_form(
            step_id="control_target",
            data_schema=_control_target_schema({**self._defaults(), **self._data}, mode),
            errors=errors,
        )


class EssManagerConfigFlow(_EssManagerSteps, config_entries.ConfigFlow, domain=DOMAIN):
    """Initial setup of one ESS Manager instance - see _EssManagerSteps for
    the page order. The last page (`control`, or `control_target` when direct
    control is chosen) creates the config entry.
    """

    # 2 as of v0.3.0 - see __init__.async_migrate_entry.
    VERSION = 2

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._seed_values = True

    def _defaults(self) -> dict[str, Any]:
        return {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        errors: dict[str, str] = {}
        if user_input is not None:
            data = _clean(user_input)
            errors = self._sensors_errors(data)
            if not errors:
                self._data = data
                return await self._async_after_sensors()
        return self.async_show_form(
            step_id="user", errors=errors, data_schema=_sensors_schema(
                {CONF_PRICE_FORECAST: _default_price_source(self.hass.config.country), **(user_input or {})}, include_name=True)
        )

    async def _async_finish(self, data: dict[str, Any]):
        await self.async_set_unique_id(f"{DOMAIN}_{data[CONF_NAME].lower().replace(' ', '_')}")
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=data[CONF_NAME], data=data)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry) -> "EssManagerOptionsFlow":
        return EssManagerOptionsFlow()


class EssManagerOptionsFlow(_EssManagerSteps, config_entries.OptionsFlow):
    """Configure - the same pages as setup (see _EssManagerSteps), pre-filled
    with the current settings, except that the name and the values that
    became `number` entities at setup (capacity, normal charge/discharge
    speed, min/max SOC) aren't asked again - adjust those on the number
    entities. Max battery charge/discharge speed are the exception: a fixed
    hardware property with no number entity, so they're editable here.

    Does NOT store `config_entry` itself in `__init__` - recent Home
    Assistant core versions set `self.config_entry` automatically after
    constructing the flow, and an integration that assigns it manually
    crashes the options flow with a generic 500 error.
    """

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._seed_values = False

    def _defaults(self) -> dict[str, Any]:
        return {**self.config_entry.data, **self.config_entry.options}

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        errors: dict[str, str] = {}
        if user_input is not None:
            data = _clean(user_input)
            errors = self._sensors_errors(data)
            if not errors:
                self._data = data
                return await self._async_after_sensors()
        current = {**self._defaults(), **(user_input or {})}
        return self.async_show_form(
            step_id="init", errors=errors, data_schema=_sensors_schema(
                {**current, CONF_PRICE_FORECAST: price_source_chosen(
                    current.get(CONF_PRICE_FORECAST), self.hass.config.country)}, include_name=False)
        )

    async def _async_finish(self, data: dict[str, Any]):
        # Saving options replaces them entirely, so start from the previous
        # options: settings on pages that were skipped this time (e.g. the
        # full-charge sensors while that plan is switched off) are kept
        # rather than silently dropped.
        return self.async_create_entry(title="", data={**self.config_entry.options, **data})
