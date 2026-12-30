"""What came in and went out per hour (as of 2026.12.33): bought, sold, solar,
into and out of the battery (kWh) and the battery's level (%), from the meters
of the Energy dashboard. Only for the shared diagnostics (share.py) - the
diagnostics themselves hold no hours of earlier days.

Home Assistant keeps these hourly figures for good, so the first time a whole
year goes along; after that the last days, a bit overlapping: an hour can get
its figures later.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from homeassistant.core import HomeAssistant

from .const import CONF_BATTERY_SOC_ENTITY
from .energy_source import async_get_energy_prefs
from .statistics_source import async_fetch_hourly_change, async_fetch_hourly_means
from .usage_forecast import energy_prefs_to_sources

HOUR = 3600
FIRST_DAYS = 366
OVERLAP_HOURS = 72
CHUNK = timedelta(days=31)          # the recorder can do something else in between
FIELDS = ("import", "export", "solar", "battery_charge", "battery_discharge")


def until(now: float) -> int:
    """The end of the last hour that has its figures: they come a few minutes after the hour."""
    return int(now - 900) // HOUR * HOUR


def columns(sources: dict[str, list[str]], changes: dict[str, dict[int, float]], levels: dict[int, float],
            start: int, end: int) -> dict[str, Any]:
    """{start, <field>: [per hour]}: several meters together, None for an hour none of them has. Without a meter the
    whole column is None, so "no solar meter" isn't the same as "no sun"."""
    out: dict[str, Any] = {"start": start, "step": HOUR}
    for field in FIELDS:
        meters = [changes.get(sid) or {} for sid in sources.get(field) or []]
        out[field] = None
        if meters:
            hours = []
            for t in range(start, end, HOUR):
                values = [m[t] for m in meters if t in m]
                hours.append(round(max(sum(values), 0.0), 3) if values else None)
            out[field] = hours
    out["soc"] = [None if t not in levels else round(levels[t], 1) for t in range(start, end, HOUR)] if levels else None
    # nothing from before the meters were there
    first = min((i for f in (*FIELDS, "soc") for i, v in enumerate(out[f] or []) if v is not None), default=None)
    if first:
        out["start"] = start + first * HOUR
        for f in (*FIELDS, "soc"):
            out[f] = out[f][first:] if out[f] else out[f]
    return out


async def async_energy_hours(hass: HomeAssistant, conf: dict[str, Any], known: Optional[float], now: float) -> tuple[Optional[dict[str, Any]], int]:
    """(the hours since `known`, what they reach to). None without the Energy dashboard's meters."""
    end = until(now)
    start = end - FIRST_DAYS * 24 * HOUR
    if known:
        start = max(start, int(known) // HOUR * HOUR - OVERLAP_HOURS * HOUR)
    sources = energy_prefs_to_sources(await async_get_energy_prefs(hass))
    ids = {sid for field in FIELDS for sid in sources.get(field) or []}
    if not ids:
        return None, end
    return await async_read_hours(hass, sources, conf.get(CONF_BATTERY_SOC_ENTITY), start, end), end


async def async_read_hours(hass: HomeAssistant, sources: dict[str, list[str]], soc: Optional[str], start: int, end: int) -> dict[str, Any]:
    ids = {sid for field in FIELDS for sid in sources.get(field) or []}
    changes: dict[str, dict[int, float]] = {}
    levels: dict[int, float] = {}
    at, last = (datetime.fromtimestamp(t, timezone.utc) for t in (start, end))
    while at < last:
        stop = min(at + CHUNK, last)
        for sid, rows in (await async_fetch_hourly_change(hass, ids, at, stop)).items():
            changes.setdefault(sid, {}).update(rows)
        if soc:
            levels.update((await async_fetch_hourly_means(hass, [soc], at, stop)).get(soc) or {})
        at = stop
    return await hass.async_add_executor_job(columns, sources, changes, levels, start, end)
