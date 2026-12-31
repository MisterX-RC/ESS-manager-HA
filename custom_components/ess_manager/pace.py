"""The speed per charge and sale (as of 2026.12.40).

Three things that build on the inverter's measured efficiency
(inverter_efficiency.py), all off until switched on:

- the measured percentages taken over in the settings, once there's enough
  measured (`adoptable`);
- a charge or a sale of surplus on the speed that's cheapest (`Curve`,
  `speeds`, `pick_charge`, `pick_sale`): slower loses less in the inverter,
  but takes more quarters. The set speeds are then the highest. A power that
  isn't clearly better (EVEN) counts as the full speed's, so on an inverter
  that's the same at every power nothing changes;
- half an hour of a planned charge or sale on a power that isn't measured yet
  (`plan_trial`), so the chart gets complete by itself.

The inverter's own usage runs on whether the battery works or not, so it's
not a loss of a slow charge: only what grows with the power counts.

Pure: powers in kW at the battery, 15-minute units from today's midnight.
"""
from __future__ import annotations

import math
from typing import Any, Callable, Optional

from .inverter_efficiency import BANDS_KW, band

ADOPT_DAYS = 7          # days measured per side before the percentages can be taken over
ADOPT_STEP = 0.5        # the settings' own step
NEEDED_BANDS = 3        # powers measured, from the full speed down
SLOWER = (0.75, 0.5, 0.34)      # of the full speed
EVEN = 0.01             # less apart than this: the same
BETTER = 0.005          # a slower speed has to be this share cheaper
TRIAL_UNITS = 2         # half an hour: at least three steady 5 minutes
TRIAL_COST = 0.05       # what moving that energy may cost at most
TRIAL_AGAIN_S = 36 * 3600       # the outcome is known the next noon
SIDES = ("charge", "discharge")


def adoptable(card: Optional[dict[str, Any]]) -> dict[str, Any]:
    """{"charge", "discharge": the percentages for the settings} once both
    sides and the battery are measured well enough, else {"days": how many
    are still to come} or {} when it isn't a matter of time."""
    if not card or card.get("odd") or card.get("missing"):
        return {}
    if (card.get("battery") or {}).get("percent") is None:
        return {}
    days = min(int(card[side].get("days") or 0) for side in SIDES)
    if days < ADOPT_DAYS:
        return {"days": ADOPT_DAYS - days}
    if any(card[side].get("together") is None for side in SIDES):
        return {}
    return {side: min(max(round(card[side]["together"] / ADOPT_STEP) * ADOPT_STEP, 50.0), 100.0) for side in SIDES}


def needed_bands(full_kw: float) -> list[tuple[float, float]]:
    """The powers that have to be measured: the bands from the full speed
    down, as (from, to)."""
    limits = (0.0, *BANDS_KW, math.inf)
    below = [(a, min(b, full_kw)) for a, b in zip(limits, limits[1:]) if a < 0.95 * full_kw]
    return below[-NEEDED_BANDS:]


class Curve:
    """One side's measured loss, for the speeds up to `full_kw`."""

    def __init__(self, side: str, found: Optional[dict[str, Any]], full_kw: float, battery_percent: Optional[float] = None,
                 usable: bool = True) -> None:
        self.side, self.full_kw = side, max(float(full_kw or 0.0), 0.0)
        points = [p[0] for p in (found or {}).get("points") or []] if usable else []
        seen = {band(kw) for kw in points}
        self.bands = [(a, b, band(a) in seen) for a, b in needed_bands(self.full_kw)]
        self.loss = (found or {}).get("loss")
        self.lowest = min(points, default=0.0)
        self.half = (battery_percent / 100.0) ** 0.5 if battery_percent else 1.0
        self.ready = bool(self.loss) and len(self.bands) == NEEDED_BANDS and all(ok for _, _, ok in self.bands)

    def efficiency(self, kw: float, house_kw: float = 0.0) -> float:
        """What a charge or sale at `kw` (battery side) adds in the battery
        per kWh from the grid, or gives the grid per kWh from the battery.
        `house_kw`: what the battery gives the house anyway."""
        _, b, c = self.loss
        kw = max(kw, 0.01)
        if self.side == "charge":
            return self.half / (1.0 + b + c * kw)
        house = min(max(house_kw, 0.0), kw - 0.01)
        return max(1.0 - b - c * (kw + house), 0.3) * self.half

    def speeds(self) -> list[float]:
        """The slower speeds worth looking at: measured, and clearly better
        than the full speed. Empty: always the full speed."""
        if not self.ready:
            return []
        best = self.efficiency(self.full_kw)
        out = [round(self.full_kw * part, 1) for part in SLOWER]
        return [kw for kw in dict.fromkeys(out)
                if kw >= max(0.9 * self.lowest, 0.5) and kw < self.full_kw and self.efficiency(kw) - best >= EVEN]

    def as_dict(self) -> dict[str, Any]:
        return {"ready": self.ready, "even": self.ready and not self.speeds(), "full_kw": round(self.full_kw, 2),
                "bands": [[round(a, 1), round(b, 1), ok] for a, b, ok in self.bands]}


def charge_cost(plan: dict[str, Any], imports: list[float], buy: list[float], hold_factor: float) -> tuple[float, float]:
    """(EUR, kWh in the battery) of a low charge plan with everything it
    planned: its blocks and the house from the grid."""
    cost = kwh = 0.0
    for b in plan.get("blocks") or []:
        units = [u for u in range(b["start_unit"], b["end_unit"]) if u < min(len(buy), len(imports))]
        total = sum(b.get("rates") or [])
        if not units or total <= 0:
            continue
        kwh += b["kwh"]
        cost += min(b["kwh"] / total, 1.0) * sum(imports[u] * buy[u] for u in units)
    for u, k in zip(plan.get("grid_units") or [], plan.get("grid_unit_kwh") or []):
        if u < len(buy):
            kwh += k
            cost += k * hold_factor * buy[u]
    return cost, kwh


def pick_charge(full: tuple[float, float], slower: list[tuple[float, float]]) -> Optional[int]:
    """Which of the slower plans is cheaper than the one at full speed (its
    index), or None. Both as charge_cost; more or less energy counts at what
    the full speed's costs."""
    cost, kwh = full
    if kwh <= 0:
        return None
    each = cost / kwh
    best, best_gain = None, max(BETTER * abs(cost), 0.005)
    for i, (c, k) in enumerate(slower):
        if k < 0.8 * kwh:       # doesn't bring in what's needed
            continue
        gain = cost - c + (k - kwh) * each
        if gain > best_gain:
            best, best_gain = i, gain
    return best


def sale_value(plan: dict[str, Any], sell: list[float], efficiency: float) -> float:
    """EUR per kWh out of the battery."""
    total = value = 0.0
    for b in plan.get("blocks") or []:
        prices = [sell[u] for u in range(b["start_unit"], b["end_unit"]) if u < len(sell)]
        if prices:
            total += b["kwh"]
            value += b["kwh"] * sum(prices) / len(prices)
    return value / total * efficiency if total > 0 else -math.inf


def pick_sale(full: dict[str, Any], full_value: float, slower: list[tuple[dict[str, Any], float]]) -> Optional[int]:
    """Which of the slower sales earns more than the one at full speed."""
    if full_value <= 0:
        return None
    best, best_value = None, full_value * (1.0 + BETTER)
    for i, (plan, value) in enumerate(slower):
        if (not plan.get("active") or plan.get("planned_kwh", 0.0) < 0.98 * full.get("planned_kwh", 0.0)
                or len(plan.get("overflow_to_grid") or []) != len(full.get("overflow_to_grid") or [])):
            continue
        if value > best_value:
            best, best_value = i, value
    return best


def missing_powers(curve: Curve) -> list[float]:
    """The powers to try, the fastest first (it costs least)."""
    return [round((a + b) / 2, 1) for a, b, ok in reversed(curve.bands) if not ok]


def plan_trial(plan: dict[str, Any], side: str, powers: list[float], cur_unit: int, first_unit: int,
               speed_at: Callable[[int], float], dark: Callable[[int], bool], prices: list[float],
               busy: Callable[[int], bool], efficiency: float) -> Optional[dict[str, Any]]:
    """Half an hour of the running block at a power that isn't measured yet:
    the plan with `trial` in it and as many quarters longer as that takes, or
    None. `first_unit`: the first whole quarter that's left. Only in the dark,
    slower than it would go, ready before it's needed, and for at most
    TRIAL_COST."""
    start, end = max(plan["start_unit"], first_unit), plan["end_unit"]
    blocks = plan.get("blocks") or []
    after = blocks[1]["start_unit"] if len(blocks) > 1 else math.inf
    due = plan.get("breach_unit", math.inf)
    if due <= plan["start_unit"] + 4:       # already below its minimum: there's no moment to be ready before
        due = math.inf
    limit = min(due, after, len(prices))
    for kw in powers:
        best = None
        for u in range(start, end - TRIAL_UNITS + 1):
            mine = range(u, u + TRIAL_UNITS)
            if any(not dark(x) or speed_at(x) * 0.85 < kw for x in mine):
                continue
            short = sum(speed_at(x) - kw for x in mine) / 4.0
            to, left = end, short
            while left > 1e-6 and to < limit and not busy(to) and speed_at(to) > 0:
                left -= speed_at(to) / 4.0
                to += 1
            if left > 1e-6:
                continue
            now_, later = sum(prices[x] for x in mine) / TRIAL_UNITS, sum(prices[end:to]) / (to - end)
            cost = short / efficiency * (later - now_) if side == "charge" else short * efficiency * (now_ - later)
            if cost <= TRIAL_COST and (best is None or cost < best[0] - 1e-9):
                best = (cost, u, to)
        if best is None:
            continue
        cost, u, to = best
        out = {**plan, "end_unit": to, "units_needed": to - plan["start_unit"],
               "trial": {"kw": kw, "start_unit": u, "end_unit": u + TRIAL_UNITS, "cost": round(cost, 3)}}
        if blocks:
            first = {**blocks[0], "end_unit": to}
            if first.get("rates"):
                # the same energy over its quarters, for drawing it
                first["rates"] = [*first["rates"], *[first["rates"][-1]] * (to - end)]
                out["grid_rates"] = first["rates"]
            out["blocks"] = [first, *blocks[1:]]
        return out
    return None


def battery_kw(plan: Optional[dict[str, Any]], cur_unit: int) -> Optional[float]:
    """The battery speed the running block asks for now, None for the set one."""
    if not plan or not plan.get("active") or not plan.get("start_unit", -1) <= cur_unit < plan.get("end_unit", -1):
        return None
    trial = plan.get("trial") or {}
    if trial and trial["start_unit"] <= cur_unit < trial["end_unit"]:
        return float(trial["kw"])
    return plan.get("battery_kw")
