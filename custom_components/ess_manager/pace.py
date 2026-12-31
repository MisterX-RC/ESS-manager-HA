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
- half an hour of a planned charge or sale on each power that isn't measured
  yet (`plan_trials`), so the chart gets complete by itself.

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
FROM_SHARE = 0.2        # powers below this share of the highest don't matter for a charge or sale
# the set speed's steps in three parts, by their middle: slow, halfway, near the top. With one
# measured in each a speed can be chosen
PARTS = (0.5, 0.8)
SLOWER = (0.75, 0.5, 0.34)      # of the full speed
EVEN = 0.01             # less apart than this: the same
BETTER = 0.005          # a slower speed has to be this share cheaper
TRIAL_UNITS = 2         # half an hour: at least three steady 5 minutes
TRIAL_COST = 0.05       # what moving that energy may cost at most
TRIAL_AGAIN_S = 36 * 3600       # the outcome is known the next noon
GRID_ABOVE = 1.25       # trying above the set speed: at most this much from the grid per kW in the battery
TRIAL_TIMES = 3         # without an outcome that often (the inverter can't do it): not for a month
TRIAL_REST_S = 30 * 86400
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


def bands_up_to(top_kw: float, set_kw: Optional[float] = None) -> list[tuple[float, float]]:
    """The powers to measure up to `top_kw`, as (from, to); from what matters
    for the set speed when that's lower."""
    limits = (0.0, *BANDS_KW, math.inf)
    low = FROM_SHARE * min(top_kw, set_kw or top_kw)
    return [(max(a, 0.2), min(b, top_kw)) for a, b in zip(limits, limits[1:]) if b > low and a < 0.95 * top_kw]


class Curve:
    """One side's measured loss, for the speeds up to `full_kw`. `learn_kw`
    (as of 2026.12.42): up to where powers are tried, the set speed or the
    battery's highest."""

    def __init__(self, side: str, found: Optional[dict[str, Any]], full_kw: float, battery_percent: Optional[float] = None,
                 usable: bool = True, learn_kw: Optional[float] = None) -> None:
        self.side, self.full_kw = side, max(float(full_kw or 0.0), 0.0)
        self.learn_kw = max(float(learn_kw or 0.0), self.full_kw)
        self.points = [p[0] for p in (found or {}).get("points") or []] if usable else []
        seen = {band(kw) for kw in self.points}
        self.bands = [(a, b, band(a) in seen) for a, b in bands_up_to(self.learn_kw, self.full_kw)]
        self.loss = (found or {}).get("loss")
        self.lowest = min(self.points, default=0.0)
        self.half = (battery_percent / 100.0) ** 0.5 if battery_percent else 1.0
        # per part of the set speed without a measurement yet: its steps
        parts: dict[int, list[int]] = {}
        for a, b in bands_up_to(self.full_kw):
            parts.setdefault(sum((a + b) / 2 >= p * self.full_kw for p in PARTS), []).append(band(a))
        self.open = [part for part in parts.values() if not seen.intersection(part)]
        self.ready = bool(self.loss) and self.full_kw > 0 and not self.open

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

    def _first_open(self) -> list[float]:
        """Per part that's still open the power that's tried first."""
        order = missing_powers(self)
        return sorted(next(kw for kw in order if band(kw) in part) for part in self.open)

    def as_dict(self) -> dict[str, Any]:
        return {"ready": self.ready, "even": self.ready and not self.speeds(), "full_kw": round(self.full_kw, 2),
                "learn_kw": round(self.learn_kw, 2), "open": self._first_open(),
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
    """The powers to try: first the ones a speed can't be chosen without, then
    where the largest gap between the measured powers is; the fastest first
    when that's the same (it costs least)."""
    def order(kw: float) -> tuple:
        needed = any(band(kw) in part for part in curve.open)
        return not needed, -round(min((abs(kw - p) for p in curve.points), default=0.0), 1), -kw

    return sorted((round((a + b) / 2, 2) for a, b, ok in curve.bands if not ok), key=order)


def tried(before: Any, now_ts: float) -> dict[str, float]:
    """A power that's being tried: not again before `until`, a month after
    TRIAL_TIMES. `before`: what this gave the last time (up to 2026.12.41 only
    the moment)."""
    if isinstance(before, dict) and now_ts < before.get("until", 0.0):
        return before
    times = (before.get("times", 0) if isinstance(before, dict) else 0) + 1
    if times >= TRIAL_TIMES:
        return {"until": now_ts + TRIAL_REST_S, "times": 0}
    return {"until": now_ts + TRIAL_AGAIN_S, "times": times}


def may_try(before: Any, now_ts: float) -> bool:
    return now_ts >= (before.get("until", 0.0) if isinstance(before, dict) else float(before or 0.0))


def plan_trials(plan: dict[str, Any], side: str, powers: list[float], first_unit: int,
                speed_at: Callable[[int], float], top_at: Callable[[int], float], dark: Callable[[int], bool],
                prices: list[float], busy: Callable[[int], bool], efficiency: float) -> Optional[dict[str, Any]]:
    """Half an hour of the running block at each power that isn't measured
    yet, as many as fit (one per block up to 2027.1.0-b2): the plan with
    `trials` in it in the order they're done, or None. `powers`: the most
    wanted first. Slower than it goes (`speed_at`): as many quarters longer as
    that takes, ready before it's needed. Faster (up to `top_at`): it stops
    that much sooner. `first_unit`: the first whole quarter that's left. Only
    in the dark, and each for at most TRIAL_COST."""
    start, end = max(plan["start_unit"], first_unit), plan["end_unit"]
    blocks = plan.get("blocks") or []
    after = blocks[1]["start_unit"] if len(blocks) > 1 else math.inf
    due = plan.get("breach_unit", math.inf)
    if due <= plan["start_unit"] + 4:       # already below its minimum: there's no moment to be ready before
        due = math.inf
    limit = min(due, after, len(prices))
    kwh = blocks[0].get("kwh", 0.0) if blocks else plan.get("target_kwh", 0.0)
    per_kwh = 1.0 / efficiency if side == "charge" else -efficiency
    taken: dict[int, float] = {}            # quarter -> the power tried in it
    trials: list[dict[str, Any]] = []
    spare = 0.0                             # what the last added quarter still has room for

    def in_time(with_: dict[int, float]) -> bool:
        """The block isn't done before its last trial is over."""
        return sum(with_.get(x, speed_at(x)) for x in range(start, max(with_) + 1)) / 4.0 <= kwh + 1e-6

    for kw in powers:
        best = None
        for u in range(start, min(end, len(prices)) - TRIAL_UNITS + 1):
            mine = range(u, u + TRIAL_UNITS)
            # (at the block's own speed it's measured anyway)
            if any(x in taken or not dark(x) or kw > (top_at(x) if top_at(x) > speed_at(x) else 0.95 * speed_at(x)) for x in mine):
                continue
            short = sum(speed_at(x) - kw for x in mine) / 4.0
            now_ = sum(prices[x] for x in mine) / TRIAL_UNITS
            to, room = end, spare
            if short > 0:
                left = short - spare
                while left > 1e-6 and to < limit and not busy(to) and speed_at(to) > 0:
                    left -= speed_at(to) / 4.0
                    to += 1
                if left > 1e-6:
                    continue
                room = -left
                later = sum(prices[end:to]) / (to - end) if to > end else prices[end - 1]
            else:
                rest = [prices[x] for x in range(start, min(end, len(prices))) if x not in mine and x not in taken]
                later = sum(rest) / len(rest) if rest else now_
            if (short <= 0 or taken) and not in_time({**taken, **dict.fromkeys(mine, kw)}):
                continue
            cost = short * per_kwh * (later - now_)
            if cost <= TRIAL_COST and (best is None or cost < best[0] - 1e-9):
                best = (cost, u, to, room)
        if best is None:
            continue
        cost, u, end, spare = best
        taken.update(dict.fromkeys(range(u, u + TRIAL_UNITS), kw))
        trials.append({"kw": kw, "start_unit": u, "end_unit": u + TRIAL_UNITS, "cost": round(cost, 3)})
    if not trials:
        return None
    out = {**plan, "end_unit": end, "units_needed": end - plan["start_unit"], "trials": sorted(trials, key=lambda t: t["start_unit"])}
    if blocks:
        first = {**blocks[0], "end_unit": end}
        if first.get("rates"):
            # the same energy over its quarters, for drawing it
            first["rates"] = [*first["rates"], *[first["rates"][-1]] * (end - plan["end_unit"])]
            out["grid_rates"] = first["rates"]
        out["blocks"] = [first, *blocks[1:]]
    return out


def trial_now(plan: Optional[dict[str, Any]], cur_unit: int, or_next: bool = False) -> Optional[dict[str, Any]]:
    """The power being tried in this quarter; `or_next`: else the first one still to come."""
    if not plan or not plan.get("active"):
        return None
    return next((t for t in plan.get("trials") or [] if cur_unit < t["end_unit"] and (or_next or t["start_unit"] <= cur_unit)), None)


def battery_kw(plan: Optional[dict[str, Any]], cur_unit: int) -> Optional[float]:
    """The battery speed the running block asks for now, None for the set one."""
    if not plan or not plan.get("active") or not plan.get("start_unit", -1) <= cur_unit < plan.get("end_unit", -1):
        return None
    if (trial := trial_now(plan, cur_unit)) is not None:
        return float(trial["kw"])
    return plan.get("battery_kw")
