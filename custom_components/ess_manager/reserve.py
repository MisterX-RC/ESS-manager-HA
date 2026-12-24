"""Emergency reserve (as of 2026.12.14) - pure Python, no Home Assistant.

What the battery keeps for a power cut: enough for the house's BASE LOAD for
the set number of hours. The base load - what always runs (fridge, network,
standby), without cooking, washing or a heat pump/car with its own meter -
comes from the same hourly statistics as the usage forecast: per day the
mean of the three lowest consecutive hours, and the median of that over 14
days, so a single odd day hardly counts.

The reserve only counts where the battery would otherwise run out: per
forecast hour the floor is the LOWEST of
- base load x hours, and
- what the house takes out of the battery over the following hours without
  the grid (forecast usage minus solar, no planned charge).
With the sun about to take over the second one is small, so the battery may
still go down to the surplus minimum; on a winter night the first one holds.
Worked out per forecast hour, a planned charge doesn't switch it off again.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from statistics import median
from typing import Any, Optional, Sequence

HOUR_SECONDS = 3600

LOW_HOURS = 3           # the lowest run of consecutive hours of a day
MIN_DAY_HOURS = 20      # a day with fewer measured hours doesn't count
MIN_LOAD_KW = 0.02      # below this the statistics have a gap, not a house
WINDOW_DAYS = 14        # the median's window
MIN_WINDOW_DAYS = 7     # an earlier window counts with at least this many days
MIN_DAYS = 3            # fewer measured days: no base load yet

MAX_SHARE = 0.8         # the reserve never asks for more of the battery
CATCH_UP_HOURS = 12     # below the reserve: refilled in the cheapest quarters within this
TOLERANCE_KWH = 0.02


def day_low(values: Sequence[Optional[float]]) -> Optional[float]:
    """The mean of a day's lowest LOW_HOURS consecutive hours (kWh per hour
    = kW); None for a day that isn't measured well enough."""
    if sum(v is not None for v in values) < MIN_DAY_HOURS:
        return None
    runs = [values[i:i + LOW_HOURS] for i in range(len(values) - LOW_HOURS + 1)]
    means = [sum(r) / LOW_HOURS for r in runs if all(v is not None for v in r)]
    low = min(means) if means else None
    return low if low is not None and low >= MIN_LOAD_KW else None


def base_load(series: dict[int, Optional[float]], days: list[tuple[str, list[int]]]) -> Optional[dict[str, Any]]:
    """The base load from the hourly usage; `days` oldest first. now_kw: the
    last 14 days, normal_kw: the lowest 14 days of all - so a heater that
    runs day and night for a week or two doesn't raise the reserve. None
    with too few measured days."""
    lows = [day_low([series.get(e) for e in hours]) for _, hours in days]
    known = [v for v in lows if v is not None]
    if len(known) < MIN_DAYS:
        return None
    recent = [v for v in lows[-WINDOW_DAYS:] if v is not None]
    now_kw = median(recent) if len(recent) >= MIN_DAYS else median(known[-WINDOW_DAYS:])
    normal = now_kw
    for end in range(WINDOW_DAYS, len(lows) + 1):
        window = [v for v in lows[end - WINDOW_DAYS:end] if v is not None]
        if len(window) >= MIN_WINDOW_DAYS:
            normal = min(normal, median(window))
    return {"now_kw": round(now_kw, 3), "normal_kw": round(normal, 3), "days": len(known)}


def _use(net: float, charge_efficiency: float, discharge_efficiency: float) -> float:
    """What an hour takes out of the battery (kWh, - = puts in)."""
    return -net * charge_efficiency if net > 0 else -net / discharge_efficiency


def _need(uses: Sequence[float]) -> float:
    """The lowest point these hours take the battery to, as kWh to start with."""
    level = need = 0.0
    for use in uses:
        level += use
        need = max(need, level)
    return need


def floors(
    net: Sequence[float], minute: int, base_kw: Optional[float], hours: float, capacity_kwh: float,
    charge_efficiency: float = 1.0, discharge_efficiency: float = 1.0,
) -> tuple[float, float, list[float]]:
    """(the full reserve, the floor now, the floor at the end of each
    forecast hour), in kWh. `net` = solar minus usage per hour from this
    hour on, `minute` how far this hour is. All 0 while it's off or there's
    no base load yet."""
    n = int(round(hours or 0))
    if not base_kw or n <= 0 or capacity_kwh <= 0:
        return 0.0, 0.0, [0.0] * len(net)
    full = min(base_kw * n / discharge_efficiency, MAX_SHARE * capacity_kwh)
    uses = [_use(float(v or 0.0), charge_efficiency, discharge_efficiency) for v in net]
    left = (60 - minute) / 60
    first = ([uses[0] * left] if uses else []) + uses[1:n] + ([uses[n] * (1 - left)] if len(uses) > n else [])
    out = [round(min(full, _need(uses[h + 1:h + 1 + n])), 3) for h in range(len(uses))]
    return round(full, 3), round(min(full, _need(first)), 3), out


def catch_up(level_kwh: float, floor_now_kwh: float, state: Optional[dict[str, float]], now: datetime) -> Optional[dict[str, float]]:
    """Refilling the reserve in the cheapest quarters: started once when the
    battery is found below it (switched on, after a power cut, more used
    than forecast), as {"until": timestamp, "level": the level it started
    at}; dropped when it's back."""
    if level_kwh >= floor_now_kwh - (0.0 if state else TOLERANCE_KWH):
        return None
    return state or {"until": (now + timedelta(hours=CATCH_UP_HOURS)).timestamp(), "level": round(level_kwh, 3)}


def eased(
    values: Sequence[float], level_kwh: float, state: Optional[dict[str, float]], now: datetime, can_hold: bool
) -> list[float]:
    """The floors the plans work with: while refilling only the level it
    started at (the house comes from the grid; without that plan nothing),
    so it doesn't have to be bought this very quarter. The level it started
    at, not the one now: that would go up with every charge."""
    if not state or now.timestamp() >= state["until"]:
        return list(values)
    hour = now.replace(minute=0, second=0, microsecond=0).timestamp()
    cap = min(level_kwh, state["level"]) if can_hold else 0.0
    return [min(v, cap) if hour + (h + 1) * HOUR_SECONDS < state["until"] else v for h, v in enumerate(values)]
