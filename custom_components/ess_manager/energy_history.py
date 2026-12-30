"""Everything the Energy dashboard's meters ever measured, once, for the shared
diagnostics' server (2026.12.35, only in the pre-release: `ess_manager.share_history`).
The nightly diagnosis holds the past year at most (energy_hours.py)."""
from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any, Optional

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import CONF_BATTERY_SOC_ENTITY
from .energy_hours import FIELDS, HOUR, async_read_hours, until
from .energy_source import async_get_energy_prefs
from .usage_forecast import energy_prefs_to_sources

PART_HOURS = 366 * 24           # one packet, well within what the server takes
BEGIN = datetime(2015, 1, 1, tzinfo=timezone.utc)       # long before there were statistics


def cost_ids(prefs: Optional[dict[str, Any]], made: Any) -> tuple[set[str], set[str]]:
    """The statistics of what buying cost and selling brought: chosen in the Energy dashboard, or `made` by Home
    Assistant from a price there ({meter: cost sensor})."""
    made = made if isinstance(made, dict) else {}
    paid: set[str] = set()
    got: set[str] = set()
    for source in (prefs or {}).get("energy_sources") or []:
        if not isinstance(source, dict) or source.get("type") != "grid":
            continue
        for flow in (source, *(source.get("flow_from") or []), *(source.get("flow_to") or [])):
            for meter, chosen, out in (("stat_energy_from", "stat_cost", paid), ("stat_energy_to", "stat_compensation", got)):
                if flow.get(meter) and (sid := flow.get(chosen) or made.get(flow[meter])):
                    out.add(sid)
    return paid, got


async def _async_statistics(hass: HomeAssistant, ids: set[str], period: str) -> dict[str, dict[int, float]]:
    raw = await get_instance(hass).async_add_executor_job(
        statistics_during_period, hass, BEGIN, None, ids, period, None, {"change"}
    )
    return {sid: {int(r["start"]): float(r["change"]) for r in rows if r.get("change") is not None} for sid, rows in raw.items()}


async def _async_costs(hass: HomeAssistant, prefs: Optional[dict[str, Any]], now: float) -> list[list[Any]]:
    """[local day, paid, got] of every whole day with a cost, as the Energy dashboard shows it."""
    paid, got = cost_ids(prefs, (hass.data.get("energy") or {}).get("cost_sensors"))
    if not paid:
        return []
    rows = await _async_statistics(hass, paid | got, "day")
    today = dt_util.as_local(dt_util.utc_from_timestamp(now)).date()
    out = []
    for t in sorted({t for sid in paid for t in rows.get(sid) or {}}):
        day = dt_util.as_local(dt_util.utc_from_timestamp(t)).date()
        if day < today:
            out.append([day.isoformat(), *(round(sum((rows.get(sid) or {}).get(t, 0.0) for sid in ids), 4) for ids in (paid, got))])
    return out


async def async_energy_history(hass: HomeAssistant, conf: dict[str, Any], now: float) -> AsyncIterator[dict[str, Any]]:
    """The packets' contents, the oldest first; none without meters or statistics."""
    prefs = await async_get_energy_prefs(hass)
    sources = energy_prefs_to_sources(prefs)
    ids = {sid for field in FIELDS for sid in sources.get(field) or []}
    if not ids:
        return
    months = await _async_statistics(hass, ids, "month")
    first = min((t for rows in months.values() for t in rows), default=None)
    if first is None:
        return
    costs = await _async_costs(hass, prefs, now)
    end = until(now)
    start = first // HOUR * HOUR
    while start < end:
        stop = min(start + PART_HOURS * HOUR, end)
        hours = await async_read_hours(hass, sources, conf.get(CONF_BATTERY_SOC_ENTITY), start, stop)
        if any(v is not None for f in (*FIELDS, "soc") for v in hours[f] or []):
            yield {"energy": hours, "costs": costs}
            costs = []
        start = stop
