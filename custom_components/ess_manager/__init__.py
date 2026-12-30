"""The ESS Manager integration - battery/solar/price-aware charge and
discharge planning, ported from a hand-written Home Assistant template
sensor into a configurable, HACS-installable custom integration.
"""
from __future__ import annotations

import logging
from datetime import timedelta
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.event import async_track_time_change, async_track_time_interval
from homeassistant.loader import async_get_integration

from .const import (
    CONF_CONTROL_MODE,
    CONF_NAME,
    CONF_USAGE_SOURCE,
    CONTROL_MODE_OFF,
    CONTROL_MODE_NUMBER,
    DEFAULT_NAME,
    DOMAIN,
    PLATFORMS,
    QUARTER_REFRESH_SECOND,
    FAST_LOOP_SECONDS,
    REMOVED_CONFIG_KEYS,
    REMOVED_USAGE_SOURCE_LABELS,
    REMOVED_USAGE_SOURCES,
    SUPPORTED_USAGE_SOURCES,
    USAGE_SOURCE_ENERGY_DASHBOARD,
)
from .coordinator import EssManagerCoordinator
from .problems import PROBLEM_KINDS
from .energy_source import async_get_energy_prefs
from .share import TICK as SHARE_TICK, Share
from .services import async_setup_services, async_unload_services
from .usage_forecast import energy_prefs_to_sources

_LOGGER = logging.getLogger(__name__)

# Dashboard cards (as of v0.4.4) - see frontend/ess-manager-cards.js.
CARDS_FILE = Path(__file__).parent / "frontend" / "ess-manager-cards.js"
CARDS_URL = f"/{DOMAIN}/ess-manager-cards.js"
_FRONTEND_REGISTERED = f"{DOMAIN}_frontend_registered"
# Added to the dashboard resource's URL, so it differs from the extra module's.
RESOURCE_SUFFIX = "resource=1"

README_USAGE_URL = "https://github.com/MisterX-RC/ESS-manager-HA/blob/main/docs/battery-planning.md#household-usage-forecast"


def _issue_id(kind: str, entry: ConfigEntry) -> str:
    return f"{kind}_{entry.entry_id}"


# Repairs issue ids used by this integration, per entry. The v0.2.10-0.2.20
# "deprecated_usage_source" notice is only listed so it gets cleaned up.
_ISSUE_KINDS = ("usage_source_switched", "usage_source_removed", "deprecated_usage_source", "usage_forecast_no_history")


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """v1 -> v2 (ESS Manager 0.3.0): the external h0..h120 sensor and the
    hand-picked statistics usage sources are gone.

    - Their config keys are dropped from data and options.
    - An entry on one of them (or with no usage_source at all, which has
      always meant the external sensor) is switched to the Energy dashboard
      source when the Energy dashboard has a grid source, with a Repairs
      notice asking to check the forecast. Otherwise its source stays as it
      was, so setup shows a Repairs error until a source is picked in
      Configure (see _async_update_usage_source_issue) - it never silently
      plans with zero household usage.
    - The v0.2.14-only "script" control mode becomes "off" (it has counted
      as off since v0.2.15).
    """
    if entry.version > 2:
        return False  # a newer ESS Manager was installed before - don't guess
    if entry.version == 2:
        return True

    data = {k: v for k, v in entry.data.items() if k not in REMOVED_CONFIG_KEYS}
    options = {k: v for k, v in entry.options.items() if k not in REMOVED_CONFIG_KEYS}
    for part in (data, options):
        if part.get(CONF_CONTROL_MODE) not in (None, CONTROL_MODE_OFF, CONTROL_MODE_NUMBER):
            part[CONF_CONTROL_MODE] = CONTROL_MODE_OFF

    source = {**entry.data, **entry.options}.get(CONF_USAGE_SOURCE) or "external_sensor"
    if source in REMOVED_USAGE_SOURCES:
        sources = energy_prefs_to_sources(await async_get_energy_prefs(hass))
        if sources["import"]:
            data[CONF_USAGE_SOURCE] = USAGE_SOURCE_ENERGY_DASHBOARD
            if CONF_USAGE_SOURCE in options:
                options[CONF_USAGE_SOURCE] = USAGE_SOURCE_ENERGY_DASHBOARD
            _LOGGER.warning(
                "ESS Manager (%s): usage source '%s' was removed in 0.3.0 - switched to the Energy dashboard",
                entry.title,
                source,
            )
            ir.async_create_issue(
                hass,
                DOMAIN,
                _issue_id("usage_source_switched", entry),
                is_fixable=False,
                is_persistent=True,
                severity=ir.IssueSeverity.WARNING,
                translation_key="usage_source_switched",
                translation_placeholders={
                    "entry_title": entry.title,
                    "source": REMOVED_USAGE_SOURCE_LABELS.get(source, source),
                },
                learn_more_url=README_USAGE_URL,
            )
        else:
            # Keep it explicit, so the Repairs error can name it.
            data[CONF_USAGE_SOURCE] = source

    hass.config_entries.async_update_entry(entry, data=data, options=options, version=2)
    _LOGGER.info("ESS Manager (%s): configuration migrated to version 2", entry.title)
    return True


def _async_update_usage_source_issue(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """A Repairs error while this entry has no supported usage source (only
    possible after a v2 migration that couldn't switch automatically);
    removed as soon as one is chosen. Also clears the pre-0.3.0 deprecation
    notice.
    """
    ir.async_delete_issue(hass, DOMAIN, _issue_id("deprecated_usage_source", entry))
    source = {**entry.data, **entry.options}.get(CONF_USAGE_SOURCE)
    issue_id = _issue_id("usage_source_removed", entry)
    if source in SUPPORTED_USAGE_SOURCES:
        ir.async_delete_issue(hass, DOMAIN, issue_id)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=False,
        is_persistent=False,
        severity=ir.IssueSeverity.ERROR,
        translation_key="usage_source_removed",
        translation_placeholders={
            "entry_title": entry.title,
            "source": REMOVED_USAGE_SOURCE_LABELS.get(source, str(source)),
        },
        learn_more_url=README_USAGE_URL,
    )


async def _async_register_cards(hass: HomeAssistant) -> None:
    """Serve frontend/ess-manager-cards.js and load it on every dashboard
    page, so the ESS Manager cards show up in the "Add card" picker - once
    per Home Assistant run, whatever the number of installations. The
    version in the URL makes browsers fetch the new file after an update.
    Never fails setup: without the http/frontend components (e.g. a
    headless install) there's simply no dashboard to add cards to.
    """
    if hass.data.get(_FRONTEND_REGISTERED) or getattr(hass, "http", None) is None:
        return
    hass.data[_FRONTEND_REGISTERED] = True
    try:
        try:
            from homeassistant.components.http import StaticPathConfig

            await hass.http.async_register_static_paths([StaticPathConfig(CARDS_URL, str(CARDS_FILE), False)])
        except ImportError:  # Home Assistant before 2024.7
            hass.http.register_static_path(CARDS_URL, str(CARDS_FILE), False)
        from homeassistant.components.frontend import add_extra_js_url

        integration = await async_get_integration(hass, DOMAIN)
        url = f"{CARDS_URL}?v={integration.version}"
        add_extra_js_url(hass, url)
    except Exception as err:  # noqa: BLE001 - the cards are optional, planning isn't
        _LOGGER.warning("ESS Manager: could not load the dashboard cards: %s", err)
        return
    # A different URL than the extra module above (as of 2026.10.12): the
    # browser remembers a module that failed to load under its URL for the
    # rest of the page's life, so a resource with the same URL failed along
    # with it - exactly when it was needed.
    await _async_sync_lovelace_resource(hass, f"{url}&{RESOURCE_SUFFIX}")


def _lovelace_resources(hass: HomeAssistant):
    """The dashboard resources collection when it's managed from the UI
    (storage mode), else None - in YAML mode resources live in the user's
    own configuration, which an integration doesn't touch."""
    data = hass.data.get("lovelace")
    resources = data.get("resources") if isinstance(data, dict) else getattr(data, "resources", None)
    if resources is None or not hasattr(resources, "async_create_item"):
        return None
    return resources


def _is_cards_resource(item: dict) -> bool:
    return str(item.get("url", "")).split("?", 1)[0] == CARDS_URL


async def _async_sync_lovelace_resource(hass: HomeAssistant, url: str) -> None:
    """Also load the cards as a dashboard resource (as of 2026.10.9).

    The extra module above is imported once, when the page starts - before
    the app has a connection. When that fails (the iOS app resuming with
    the network not back yet, Home Assistant restarting) the frontend never
    tries again, and every ESS Manager card shows "Configuration error"
    until the page is reloaded. Dashboard resources are loaded after the
    connection is up, so they don't have that problem. Loading the file
    twice is harmless (the cards are only defined once). Kept on the
    current version, never duplicated, removed with the last installation.
    """
    try:
        resources = _lovelace_resources(hass)
        if resources is None:
            return
        await resources.async_get_info()  # loads the collection from storage
        ours = [item for item in resources.async_items() if _is_cards_resource(item)]
        if not ours:
            await resources.async_create_item({"res_type": "module", "url": url})
            _LOGGER.info("ESS Manager: added the dashboard cards as a dashboard resource (%s)", url)
            return
        first, *extra = ours
        if first.get("url") != url or first.get("type") != "module":
            await resources.async_update_item(first["id"], {"res_type": "module", "url": url})
        for item in extra:
            await resources.async_delete_item(item["id"])
    except Exception as err:  # noqa: BLE001 - the extra module still loads the cards
        _LOGGER.warning("ESS Manager: could not add the cards as a dashboard resource: %s", err)


async def _async_remove_lovelace_resource(hass: HomeAssistant) -> None:
    try:
        resources = _lovelace_resources(hass)
        if resources is None:
            return
        await resources.async_get_info()
        for item in [item for item in resources.async_items() if _is_cards_resource(item)]:
            await resources.async_delete_item(item["id"])
    except Exception as err:  # noqa: BLE001
        _LOGGER.warning("ESS Manager: could not remove the cards' dashboard resource: %s", err)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    hass.data.setdefault(DOMAIN, {})
    await _async_register_cards(hass)

    coordinator = EssManagerCoordinator(hass, entry)

    device_info = DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.data.get(CONF_NAME, DEFAULT_NAME),
        manufacturer="ESS Manager",
        model="Battery / solar / price planner",
    )

    hass.data[DOMAIN][entry.entry_id] = {
        "coordinator": coordinator,
        "device_info": device_info,
    }

    await coordinator.share.async_load()

    # number.py must run before the coordinator's first refresh so the
    # coordinator has live `number` entities to read tunables from - see the
    # PLATFORMS ordering note in const.py.
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Before the first refresh: with no supported usage source that refresh
    # fails (the entities stay unavailable until a source is chosen), and the Repairs error must already be
    # there to say why.
    _async_update_usage_source_issue(hass, entry)

    # Not async_config_entry_first_refresh (as of 2026.10.14): when the
    # first cycle failed - typically right after a restart, with the battery
    # or price sensor not there yet - that turned setup into a retry, but
    # the number/switch/sensor platforms above were already set up. Home
    # Assistant's retry then failed on "already been setup", left the
    # entities without a working coordinator (unavailable) and the plans
    # without the number entities (so on their default values) until the
    # integration was reloaded by hand. Now a failed first cycle just leaves
    # the entities unavailable and the next cycle (a minute later) tries again.
    await coordinator.async_refresh()
    # the EV card's services (as of 2026.10.11)
    async_setup_services(hass)

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    # A cycle right at every quarter boundary (as of 2026.10.20, with the
    # one-minute interval): blocks, price quarters and the night limit
    # start and stop on time instead of up to a minute late.
    # Not async_request_refresh: that would start its 10-second cooldown, and
    # a switch or number changed right after the quarter would wait for it.
    async def _async_quarter(_now) -> None:
        await coordinator.async_refresh()

    entry.async_on_unload(
        async_track_time_change(hass, _async_quarter, minute=[0, 15, 30, 45], second=QUARTER_REFRESH_SECOND)
    )

    # The fast loop (as of 2026.10.41): while the house is taken from the
    # grid or solar is exported, the grid setpoint follows the battery's
    # power every FAST_LOOP_SECONDS - the rest of the cycle stays a minute.
    async def _async_fast(_now) -> None:
        await coordinator.async_fast_control()

    entry.async_on_unload(async_track_time_interval(hass, _async_fast, timedelta(seconds=FAST_LOOP_SECONDS)))

    # sharing the diagnostics (as of 2026.12.32): next to the cycle, so it also
    # works when that fails; does nothing while it's switched off
    entry.async_on_unload(async_track_time_interval(hass, coordinator.share.start, SHARE_TICK))

    async def _async_idle_on_stop(_event: Event) -> None:
        # Direct control: nobody supervises the battery while Home Assistant
        # is down, so don't leave a charge/discharge command running.
        await coordinator.controller.async_idle(coordinator.control_settings(), "Home Assistant stopping")
        await coordinator.async_close_decisions("Home Assistant stopping")
        # floor control: the return setpoint back as it was, heat demand as the thermostat had it
        await coordinator.async_floor_release()

    entry.async_on_unload(hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, _async_idle_on_stop))

    # the Victron EV charger's questions on the phone (as of 2026.10.27):
    # a tap or reply comes back as this Companion app event
    async def _async_ev_action(event: Event) -> None:
        action = event.data.get("action")
        if isinstance(action, str) and action.startswith("ESSEV:"):
            await coordinator.async_ev_action(action, event.data.get("reply_text"))
        elif isinstance(action, str) and action.startswith("ESSCT:"):
            await coordinator.async_capacity_test_reply(action)

    entry.async_on_unload(hass.bus.async_listen("mobile_app_notification_action", _async_ev_action))

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    # Direct control: idle the target before the integration stops
    # supervising it (unload, reload, disable, remove).
    coordinator: EssManagerCoordinator | None = hass.data.get(DOMAIN, {}).get(entry.entry_id, {}).get("coordinator")
    if coordinator is not None:
        await coordinator.controller.async_idle(coordinator.control_settings(), "integration unloaded")
        await coordinator.async_close_decisions("integration unloaded")
        # floor control (2026.10.23): the heat pump back to the thermostat
        await coordinator.async_floor_release()
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if coordinator is not None:
        # problem notices go with the integration (a reload raises them
        # again once the problem has lasted its time)
        coordinator.problems.clear_all()
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
        if not [v for v in hass.data[DOMAIN].values() if isinstance(v, dict) and "coordinator" in v]:
            async_unload_services(hass)
    elif coordinator is not None:
        coordinator.reopen_decisions()
    return unload_ok


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Deleting the installation also clears its Repairs notices, if any,
    and with the last one the cards' dashboard resource."""
    for kind in (*_ISSUE_KINDS, *PROBLEM_KINDS):
        ir.async_delete_issue(hass, DOMAIN, _issue_id(kind, entry))
    await Share(hass, entry).async_forget()
    # the last installation gone: the cards' dashboard resource goes too
    if not [e for e in hass.config_entries.async_entries(DOMAIN) if e.entry_id != entry.entry_id]:
        await _async_remove_lovelace_resource(hass)


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Options changed (e.g. re-pointed an entity) - just refresh; entity
    references are re-read from entry.data/entry.options on every cycle so
    no reload is needed.
    """
    coordinator: EssManagerCoordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    _async_update_usage_source_issue(hass, entry)
    # Saving Configure means the usage source has been looked at - the
    # "switched automatically" notice from the v2 migration has done its job.
    ir.async_delete_issue(hass, DOMAIN, _issue_id("usage_source_switched", entry))
    coordinator.invalidate_usage_forecast()
    # Settings may have changed: check running windows again (v0.5.12).
    coordinator.request_replan()
    await coordinator.async_request_refresh()
