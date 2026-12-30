"""The EV card's services (as of 2026.10.11): save or remove a charging
session; and (as of 2026.10.27, Victron charger) the plugged-in car's plan; and (as of 2026.11.52) manual charging; and (as of 2026.11.53) the grid setpoint by hand. The card passes its Status sensor as `entity_id`, which picks the
installation; with a single installation it may be left out. (as of 2026.12.10) a temporary heat pump
temperature: heat_pump_override / heat_pump_override_end."""
from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service import async_register_admin_service

from . import capacity_test
from .const import (
    DOMAIN,
    SERVICE_CAPACITY_TEST,
    SERVICE_EV_CHARGE_PLAN,
    SERVICE_EV_MANUAL,
    SERVICE_EV_SESSION_REMOVE,
    SERVICE_EV_SESSION_SAVE,
    SERVICE_HP_OVERRIDE,
    SERVICE_HP_OVERRIDE_END,
    SERVICE_FOLLOW_SEEN,
    SERVICE_MANUAL_SETPOINT,
    SERVICE_SHARE_HISTORY,
    SERVICE_SHARE_NOW,
)
from .ev_charger import CHOICES, DAYS
from .ev import MODE_DEADLINE, MODE_FIXED, MODE_SOLAR
from .ev_manual import ACTIONS, SOURCES

_LOGGER = logging.getLogger(__name__)

_NUMBER = vol.Any(None, vol.Coerce(float))

SAVE_SCHEMA = vol.Schema(
    {
        vol.Optional("entity_id"): cv.entity_id,
        vol.Optional("id"): vol.Any(None, cv.string),
        vol.Optional("start"): cv.datetime,
        vol.Optional("kwh"): vol.All(vol.Coerce(float), vol.Range(min=0, max=500)),
        vol.Optional("mode"): vol.In([MODE_FIXED, MODE_SOLAR, MODE_DEADLINE]),
        vol.Optional("deadline"): vol.Any(None, cv.datetime),
        vol.Optional("current_a"): vol.All(vol.Coerce(float), vol.Range(min=0, max=100)),
        vol.Optional("car"): vol.Any(None, cv.string),
        vol.Optional("start_soc"): _NUMBER,
        vol.Optional("target_soc"): _NUMBER,
        vol.Optional("enabled"): cv.boolean,
    }
)

REMOVE_SCHEMA = vol.Schema({vol.Optional("entity_id"): cv.entity_id, vol.Required("id"): cv.string})

PLAN_SCHEMA = vol.Schema(
    {
        vol.Optional("entity_id"): cv.entity_id,
        vol.Optional("car"): vol.Any(None, cv.string),
        vol.Required("choice"): vol.In(list(CHOICES)),
        vol.Optional("day"): vol.Any(None, vol.In(list(DAYS))),
        vol.Optional("hour"): vol.Any(None, cv.string),
        vol.Optional("soc"): vol.Any(None, vol.All(vol.Coerce(float), vol.Range(min=0, max=100))),
        vol.Optional("kwh"): vol.Any(None, vol.All(vol.Coerce(float), vol.Range(min=0, max=250))),
        vol.Optional("target_soc"): vol.Any(None, vol.All(vol.Coerce(float), vol.Range(min=0, max=100))),
        vol.Optional("current_a"): vol.Any(None, vol.All(vol.Coerce(float), vol.Range(min=0, max=100))),
    }
)

# (as of 2026.11.52) manual charging: a button (slow / fast / off) and/or where it comes from
MANUAL_SCHEMA = vol.Schema(
    {
        vol.Optional("entity_id"): cv.entity_id,
        vol.Optional("action"): vol.In(list(ACTIONS)),
        vol.Optional("source"): vol.In(list(SOURCES)),
    }
)

# (as of 2026.11.53) the grid setpoint by hand (kW, + = charge), or idle
SETPOINT_SCHEMA = vol.Schema(
    {
        vol.Optional("entity_id"): cv.entity_id,
        vol.Optional("power_kw"): vol.All(vol.Coerce(float), vol.Range(min=-20, max=20)),
        vol.Optional("idle"): cv.boolean,
    }
)

# (as of 2026.12.25) the capacity test's buttons
CAPACITY_TEST_SCHEMA = vol.Schema(
    {
        vol.Optional("entity_id"): cv.entity_id,
        vol.Required("action"): vol.In(list(capacity_test.ACTIONS)),
    }
)

OVERRIDE_SCHEMA = vol.Schema(
    {
        vol.Optional("entity_id"): cv.entity_id,
        vol.Required("temperature"): vol.All(vol.Coerce(float), vol.Range(min=5, max=30)),
        vol.Optional("until"): vol.Any(None, cv.datetime),
    }
)

OVERRIDE_END_SCHEMA = vol.Schema({vol.Optional("entity_id"): cv.entity_id})


def _coordinator(hass: HomeAssistant, call: ServiceCall):
    entries: dict[str, Any] = hass.data.get(DOMAIN, {})
    entity_id = call.data.get("entity_id")
    if entity_id:
        entry = er.async_get(hass).async_get(entity_id)
        if entry is None or entry.platform != DOMAIN or entry.config_entry_id not in entries:
            raise ServiceValidationError(f"{entity_id} is not an ESS Manager entity")
        return entries[entry.config_entry_id]["coordinator"]
    loaded = [v["coordinator"] for v in entries.values() if isinstance(v, dict) and "coordinator" in v]
    if len(loaded) != 1:
        raise ServiceValidationError("Pass the entity_id of the ESS Manager Status sensor")
    return loaded[0]


async def _async_after_edit(coordinator) -> None:
    coordinator.request_replan()
    await coordinator.async_persist_state()
    await coordinator.async_refresh()


def async_setup_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, SERVICE_EV_SESSION_SAVE):
        return

    async def _save(call: ServiceCall) -> dict[str, Any]:
        coordinator = _coordinator(hass, call)
        fields = {k: v for k, v in call.data.items() if k not in ("entity_id", "id")}
        if "start" in fields:
            fields["start"] = int(fields["start"].timestamp())
        if fields.get("deadline") is not None:
            fields["deadline"] = int(fields["deadline"].timestamp())
        try:
            session_id = coordinator.ev.save(call.data.get("id"), fields, int(coordinator.now().timestamp()))
        except KeyError as err:
            raise ServiceValidationError(f"No charging session {err}") from err
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        await _async_after_edit(coordinator)
        return {"id": session_id}

    async def _remove(call: ServiceCall) -> None:
        coordinator = _coordinator(hass, call)
        try:
            coordinator.ev.remove(call.data["id"])
        except KeyError as err:
            raise ServiceValidationError(f"No charging session {err}") from err
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        await _async_after_edit(coordinator)

    hass.services.async_register(
        DOMAIN, SERVICE_EV_SESSION_SAVE, _save, schema=SAVE_SCHEMA, supports_response=SupportsResponse.OPTIONAL
    )
    hass.services.async_register(DOMAIN, SERVICE_EV_SESSION_REMOVE, _remove, schema=REMOVE_SCHEMA)

    async def _plan(call: ServiceCall) -> None:
        coordinator = _coordinator(hass, call)
        fields = {k: v for k, v in call.data.items() if k != "entity_id"}
        try:
            coordinator.ev.set_plan(fields, int(coordinator.now().timestamp()))
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        await coordinator.async_ev_flush()
        await _async_after_edit(coordinator)

    hass.services.async_register(DOMAIN, SERVICE_EV_CHARGE_PLAN, _plan, schema=PLAN_SCHEMA)

    async def _manual(call: ServiceCall) -> None:
        coordinator = _coordinator(hass, call)
        await coordinator.async_ev_manual(call.data.get("action"), call.data.get("source"))

    hass.services.async_register(DOMAIN, SERVICE_EV_MANUAL, _manual, schema=MANUAL_SCHEMA)

    async def _setpoint(call: ServiceCall) -> None:
        coordinator = _coordinator(hass, call)
        if call.data.get("power_kw") is None and not call.data.get("idle"):
            raise ServiceValidationError("Pass power_kw or idle")
        await coordinator.async_manual_setpoint(call.data.get("power_kw"), bool(call.data.get("idle")))

    hass.services.async_register(DOMAIN, SERVICE_MANUAL_SETPOINT, _setpoint, schema=SETPOINT_SCHEMA)

    async def _capacity_test(call: ServiceCall) -> None:
        coordinator = _coordinator(hass, call)
        if call.context.user_id:
            # the test and the capacity are settings: for administrators, like the settings screen
            user = await hass.auth.async_get_user(call.context.user_id)
            if user is not None and not user.is_admin:
                raise Unauthorized(context=call.context)
        await coordinator.async_capacity_test_action(call.data["action"])

    hass.services.async_register(DOMAIN, SERVICE_CAPACITY_TEST, _capacity_test, schema=CAPACITY_TEST_SCHEMA)

    async def _follow_seen(call: ServiceCall) -> None:
        await _coordinator(hass, call).async_follow_seen()

    hass.services.async_register(DOMAIN, SERVICE_FOLLOW_SEEN, _follow_seen, schema=OVERRIDE_END_SCHEMA)

    async def _share_now(call: ServiceCall) -> None:
        try:
            arrived = await _coordinator(hass, call).share.async_send_now()
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        if not arrived:
            raise HomeAssistantError("The diagnostics didn't arrive")

    # like the settings screen it's on: for admins
    async_register_admin_service(hass, DOMAIN, SERVICE_SHARE_NOW, _share_now, schema=OVERRIDE_END_SCHEMA)

    async def _share_history(call: ServiceCall) -> dict[str, Any]:
        try:
            return await _coordinator(hass, call).share.async_send_history()
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        except RuntimeError as err:
            raise HomeAssistantError(str(err)) from err

    async_register_admin_service(hass, DOMAIN, SERVICE_SHARE_HISTORY, _share_history, schema=OVERRIDE_END_SCHEMA,
                                 supports_response=SupportsResponse.OPTIONAL)

    async def _override(call: ServiceCall) -> None:
        coordinator = _coordinator(hass, call)
        await coordinator.async_hp_override(call.data["temperature"], call.data.get("until"))

    hass.services.async_register(DOMAIN, SERVICE_HP_OVERRIDE, _override, schema=OVERRIDE_SCHEMA)

    async def _override_end(call: ServiceCall) -> None:
        await _coordinator(hass, call).async_hp_override_end()

    hass.services.async_register(DOMAIN, SERVICE_HP_OVERRIDE_END, _override_end, schema=OVERRIDE_END_SCHEMA)


def async_unload_services(hass: HomeAssistant) -> None:
    for service in (SERVICE_EV_SESSION_SAVE, SERVICE_EV_SESSION_REMOVE, SERVICE_EV_CHARGE_PLAN, SERVICE_EV_MANUAL,
                    SERVICE_MANUAL_SETPOINT, SERVICE_CAPACITY_TEST, SERVICE_FOLLOW_SEEN, SERVICE_SHARE_NOW, SERVICE_SHARE_HISTORY,
                    SERVICE_HP_OVERRIDE, SERVICE_HP_OVERRIDE_END):
        hass.services.async_remove(DOMAIN, service)
