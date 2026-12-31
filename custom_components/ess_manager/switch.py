"""Switch platform - "Automatic control" (as of v0.2.14).

Only matters when direct control is set up in Configure (a number /
input_number entity to send the setpoint to). On: the integration sends the setpoint
every cycle. Off: it sends idle once and then leaves the target alone, so
the battery can be controlled by hand (or by an existing automation) without
reconfiguring anything. Restores its state across restarts; on by default.

Hidden while it has nothing to control (as of v0.3.2): with "Status sensor
only" (an external automation acts on the Status) it's marked hidden, and
choosing a number / input_number entity in Configure shows it again - see
visibility.py for the exact rules.
"""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .const import CONF_EV_CHARGER, CONF_EV_ENABLED, DOMAIN, EV_CHARGER_VICTRON, EV_CHARGER_ZAPPI, HP_STEERING_PLAN
from .coordinator import EssManagerCoordinator
from .visibility import async_sync_visibility


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: EssManagerCoordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    device_info = hass.data[DOMAIN][entry.entry_id]["device_info"]
    async_add_entities([
        EssManagerAutomaticControlSwitch(coordinator, entry, device_info),
        EssManagerHeatPumpSteeringSwitch(coordinator, entry, device_info),
        EssManagerAutoBufferSwitch(coordinator, entry, device_info),
        EssManagerEvChargerControlSwitch(coordinator, entry, device_info),
        EssManagerCapacityTestSwitch(coordinator, entry, device_info),
        EssManagerShareSwitch(coordinator, entry, device_info),
        *(EssManagerSpeedSwitch(coordinator, entry, device_info, key) for key in SPEED_SWITCHES),
    ])


class EssManagerAutomaticControlSwitch(SwitchEntity, RestoreEntity):
    _attr_has_entity_name = True
    _attr_name = "Automatic control"
    _attr_icon = "mdi:robot-outline"

    def __init__(self, coordinator: EssManagerCoordinator, entry: ConfigEntry, device_info: DeviceInfo) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"{entry.entry_id}_automatic_control"
        self._attr_device_info = device_info
        self._attr_is_on = True

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None and last_state.state in ("on", "off"):
            self._attr_is_on = last_state.state == "on"
        self._coordinator.controller.enabled = bool(self._attr_is_on)
        if not self._attr_is_on and self._coordinator.control_settings().active:
            # (as of 2026.11.52) the EV charger can't follow its plan without the battery
            self._coordinator.set_ev_control(False)
        # Keep the control_mode/control_target attributes and the hidden
        # state current after a Configure change (the switch isn't a
        # coordinator entity otherwise; Configure only triggers a refresh).
        self.async_on_remove(self._coordinator.async_add_listener(self._handle_coordinator_update))
        self._async_sync_visibility()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._async_sync_visibility()
        self.async_write_ha_state()

    @callback
    def _async_sync_visibility(self) -> None:
        """Hidden while direct control isn't set up - see visibility.py."""
        async_sync_visibility(self, self._coordinator.control_settings().active)

    async def async_will_remove_from_hass(self) -> None:
        # The integration is being unloaded/removed: stop sending (the
        # unload itself sends idle first - see __init__.py).
        self._coordinator.controller.enabled = False

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        settings = self._coordinator.control_settings()
        return {"control_mode": settings.mode, "control_target": settings.target}

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._attr_is_on = True
        self._coordinator.controller.enabled = True
        self.async_write_ha_state()
        await self._coordinator.async_request_refresh()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._attr_is_on = False
        self._coordinator.controller.enabled = False
        # (as of 2026.11.52) the EV charger control goes off with it (the
        # charger is left as it is; the EV card's buttons drive it by hand)
        self._coordinator.set_ev_control(False)
        self.async_write_ha_state()
        await self._coordinator.controller.async_idle(
            self._coordinator.control_settings(), "automatic control switched off", force=True
        )
        await self._coordinator.async_request_refresh()


class EssManagerHeatPumpSteeringSwitch(SwitchEntity, RestoreEntity):
    """Heat pump steering (as of 2026.10.17): on, ESS Manager sets the
    thermostat (day/night temperature, the house as a buffer once the
    hour-by-hour model passed its self-check). Only there while both heat
    pump steps are on in Configure (hidden otherwise); off by default; on the
    heat pump card."""

    _attr_has_entity_name = True
    _attr_name = "Heat pump steering"
    _attr_icon = "mdi:home-thermometer-outline"

    def __init__(self, coordinator: EssManagerCoordinator, entry: ConfigEntry, device_info: DeviceInfo) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"{entry.entry_id}_heat_pump_steering"
        self._attr_device_info = device_info
        self._attr_is_on = False

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None and last_state.state in ("on", "off"):
            self._attr_is_on = last_state.state == "on"
        self._coordinator.hp_steering_on = bool(self._attr_is_on)
        self._coordinator.hp_steering_entity = self
        self.async_on_remove(self._coordinator.async_add_listener(self._handle_coordinator_update))
        self._async_sync_visibility()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._async_sync_visibility()

    @callback
    def _async_sync_visibility(self) -> None:
        async_sync_visibility(self, self._coordinator.plan_enabled(HP_STEERING_PLAN))

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._attr_is_on = True
        self._coordinator.hp_steering_on = True
        self.async_write_ha_state()
        await self._coordinator.async_request_refresh()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._attr_is_on = False
        self._coordinator.hp_steering_on = False
        self.async_write_ha_state()
        await self._coordinator.async_request_refresh()


class EssManagerAutoBufferSwitch(SwitchEntity, RestoreEntity):
    """Automatic safety buffer (as of 2026.10.22): on, the plans use the
    forecast check's advice instead of the Safety buffer number - the
    smallest buffer that covered 95 % of the last 28 days, approached by at
    most 2 %-points a day, between 2 and 30 %. Until 14 days are measured
    (and whenever it's off) the number is used. Off by default; on the
    forecast check card."""

    _attr_has_entity_name = True
    _attr_name = "Automatic safety buffer"
    _attr_icon = "mdi:shield-sync-outline"

    def __init__(self, coordinator: EssManagerCoordinator, entry: ConfigEntry, device_info: DeviceInfo) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"{entry.entry_id}_automatic_safety_buffer"
        self._attr_device_info = device_info
        self._attr_is_on = False

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None and last_state.state in ("on", "off"):
            self._attr_is_on = last_state.state == "on"
        self._coordinator.auto_buffer_on = bool(self._attr_is_on)
        self._coordinator.auto_buffer_entity_id = self.entity_id

    async def _async_set(self, on: bool) -> None:
        self._attr_is_on = on
        self._coordinator.auto_buffer_on = on
        self.async_write_ha_state()
        # another buffer: running windows are checked again
        self._coordinator.request_replan()
        await self._coordinator.async_request_refresh()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_set(False)


class EssManagerCapacityTestSwitch(SwitchEntity, RestoreEntity):
    """Yearly capacity test (as of 2026.12.25) - capacity_test.py: on, ESS
    Manager looks for a day that suits and asks before it does the test. Off
    (default): nothing is looked for, no messages; an earlier outcome stays
    in use. Switched off during a test: it stops at once, without an outcome."""

    _attr_has_entity_name = True
    _attr_name = "Yearly capacity test"
    _attr_icon = "mdi:battery-sync-outline"

    def __init__(self, coordinator: EssManagerCoordinator, entry: ConfigEntry, device_info: DeviceInfo) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"{entry.entry_id}_capacity_test"
        self._attr_device_info = device_info
        self._attr_is_on = False

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None and last_state.state in ("on", "off"):
            self._attr_is_on = last_state.state == "on"
        self._coordinator.ctest.on = bool(self._attr_is_on)

    async def _async_set(self, on: bool) -> None:
        if on:
            self._coordinator.check_capacity_test()
        self._attr_is_on = on
        self._coordinator.set_capacity_test(on)
        self.async_write_ha_state()
        await self._coordinator.async_request_refresh()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_set(False)


# (as of 2026.12.40) pace.py
SPEED_SWITCHES = {
    "dynamic_charge": ("Dynamic charge speed", "mdi:battery-charging-medium"),
    "dynamic_discharge": ("Dynamic discharge speed", "mdi:battery-arrow-down-outline"),
    "try_powers": ("Measure missing powers", "mdi:chart-bell-curve"),
    # (as of 2026.12.42) off: up to the set speed
    "try_to_max": ("Measure up to the system maximum", "mdi:speedometer"),
}


class EssManagerSpeedSwitch(SwitchEntity, RestoreEntity):
    """What builds on the measured efficiency (as of 2026.12.40), off by
    default, on the status card's settings screen: a normal charge or a sale
    of surplus on the speed that's cheapest, with the set speed as the
    highest - without enough measured powers it stays at the set speed; and
    half an hour of a planned charge or sale on a power not measured yet."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: EssManagerCoordinator, entry: ConfigEntry, device_info: DeviceInfo, key: str) -> None:
        self._coordinator, self._key = coordinator, key
        self._attr_name, self._attr_icon = SPEED_SWITCHES[key]
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = device_info
        self._attr_is_on = False

    def _use(self, on: bool) -> None:
        self._attr_is_on = on
        if self._key in ("try_powers", "try_to_max"):
            setattr(self._coordinator, self._key, on)
        else:
            self._coordinator.dynamic_speed[self._key.removeprefix("dynamic_")] = on

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        self._use(last_state is not None and last_state.state == "on")

    async def _async_set(self, on: bool) -> None:
        self._use(on)
        self.async_write_ha_state()
        # a running charge or sale is planned again, at the speed that goes with it
        self._coordinator.request_replan()
        await self._coordinator.async_request_refresh()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_set(False)


class EssManagerShareSwitch(SwitchEntity):
    """Share diagnostics (as of 2026.12.32) - share.py: on, this installation
    asks the maker's server to take part and, once approved, sends its
    diagnostics once a day. Off by default; on the status card's settings
    screen. Keeps its own state (not Home Assistant's restore), next to the
    key it belongs to."""

    _attr_has_entity_name = True
    _attr_name = "Share diagnostics"
    _attr_icon = "mdi:cloud-upload-outline"
    _attr_should_poll = False

    def __init__(self, coordinator: EssManagerCoordinator, entry: ConfigEntry, device_info: DeviceInfo) -> None:
        self._share = coordinator.share
        self._attr_unique_id = f"{entry.entry_id}_share_diagnostics"
        self._attr_device_info = device_info

    async def async_added_to_hass(self) -> None:
        self._share.listener = self.async_write_ha_state

    async def async_will_remove_from_hass(self) -> None:
        self._share.listener = None

    @property
    def is_on(self) -> bool:
        return self._share.on

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self._share.as_dict()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._share.async_set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._share.async_set(False)


class EssManagerEvChargerControlSwitch(SwitchEntity, RestoreEntity):
    """EV charger control (as of 2026.11.52): on, ESS Manager drives the
    Victron EV charger / zappi as the plugged-in car's plan says. Off, the plan
    is still shown but not followed, no EV notifications are sent, and the EV
    card's buttons (slow / fast / off) drive the charger by hand - see
    ev_manual.py. Goes off with Automatic control (the battery), and can't be
    switched on while that's off. Only there with an own charger (hidden
    otherwise); on by default; on the EV card."""

    _attr_has_entity_name = True
    _attr_name = "EV charger control"
    _attr_icon = "mdi:ev-station"

    def __init__(self, coordinator: EssManagerCoordinator, entry: ConfigEntry, device_info: DeviceInfo) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"{entry.entry_id}_ev_charger_control"
        self._attr_device_info = device_info
        self._attr_is_on = True

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        on = True
        if last_state is not None and last_state.state in ("on", "off"):
            on = last_state.state == "on"
        if self._coordinator.control_settings().active and not self._coordinator.controller.enabled:
            on = False
        self._coordinator.ev_control_entity = self
        self._coordinator.set_ev_control(on)
        self._attr_is_on = self._coordinator.ev_control_on
        self.async_on_remove(self._coordinator.async_add_listener(self._handle_coordinator_update))
        self._async_sync_visibility()

    async def async_will_remove_from_hass(self) -> None:
        if self._coordinator.ev_control_entity is self:
            self._coordinator.ev_control_entity = None

    @callback
    def sync_from_coordinator(self) -> None:
        """The coordinator changed it (Automatic control switched off)."""
        if self._attr_is_on != self._coordinator.ev_control_on:
            self._attr_is_on = self._coordinator.ev_control_on
            self.async_write_ha_state()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._async_sync_visibility()

    @callback
    def _async_sync_visibility(self) -> None:
        conf = {**self._coordinator.entry.data, **self._coordinator.entry.options}
        async_sync_visibility(self, bool(conf.get(CONF_EV_ENABLED))
                              and conf.get(CONF_EV_CHARGER) in (EV_CHARGER_VICTRON, EV_CHARGER_ZAPPI))

    async def async_turn_on(self, **kwargs: Any) -> None:
        if self._coordinator.control_settings().active and not self._coordinator.controller.enabled:
            raise HomeAssistantError("Switch Automatic control on first: the plan can't be followed without the battery")
        self._coordinator.set_ev_control(True)
        self._attr_is_on = True
        self.async_write_ha_state()
        await self._coordinator.async_request_refresh()

    async def async_turn_off(self, **kwargs: Any) -> None:
        # the charger is left as it is: from now on the card's buttons drive it
        self._coordinator.set_ev_control(False)
        self._attr_is_on = False
        self.async_write_ha_state()
        await self._coordinator.async_request_refresh()
