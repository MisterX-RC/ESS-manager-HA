"""Pure-Python port of the five planning engines, the forecast-composition
chain, and system_status - originally five self-referencing Jinja2
attributes on sensor.ess_manager (see the project handoff doc). Every
function takes plain data in and returns plain data out; the coordinator is
responsible for state access, persistence of the "prev" lock-in dicts across
update cycles, and picking which config/number values to pass in.

15-minute "price units" are used throughout, exactly as in the original:
unit 0 = today 00:00-00:15, unit 95 = today 23:45-00:00, unit 96 = tomorrow
00:00-00:15, and so on - in real time: `cur_unit` = quarters since local
midnight (units.price_unit), so the day summer time ends has 100 units and
tomorrow starts at 100 (92 the day it starts) - as of 2026.10.25.
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import Callable, Optional

from .control import (
    ACTION_CHARGE,
    ACTION_DISCHARGE,
    ACTION_IDLE,
    ACTION_NEGATIVE_PRICE_CHARGE,
    ACTION_SPIKE_DISCHARGE,
    ACTION_GRID_USE,
    ACTION_SOLAR_EXPORT,
)


def _max_per_unit(max_kw: Optional[float]) -> float:
    """The battery's own max speed per 15-minute unit (kWh), inf when not
    given. The speeds the plans run at are grid setpoints (as of 2026.10.27):
    the battery delivers the sale plus the house, but never more than this."""
    return float(max_kw) / 4 if max_kw is not None and max_kw > 0 else math.inf


def _import_at(import_per_unit, u: int) -> float:
    """What the grid imports in quarter `u` while charging (kWh): one number
    for every quarter, or per quarter (as of 2026.11.25 - at night with the
    night limit a charge doesn't import the full charge speed)."""
    if isinstance(import_per_unit, (list, tuple)):
        return float(import_per_unit[u]) if u < len(import_per_unit) else 0.0
    return float(import_per_unit)


def _hour0_start_unit(cur_unit: int, now: datetime) -> int:
    """Absolute unit at the top of the current hour."""
    return cur_unit - (now.minute // 15)


def full_charge_units(full: Optional[dict], cur_unit: int) -> dict[int, float]:
    """The quarters a scheduled or charging full charge buys in, from now
    on, with what each adds to the battery ({unit: kWh}) - all its blocks
    (as of 2026.10.33), or its one window without blocks."""
    full = full or {}
    if not full.get("active") or full.get("phase") not in ("scheduled", "charging"):
        return {}
    out: dict[int, float] = {}
    blocks = full.get("blocks") or []
    if blocks:
        for block in blocks:
            for i, u in enumerate(range(int(block["start_unit"]), int(block["end_unit"]))):
                rates = block.get("rates") or []
                if u >= cur_unit:
                    out[u] = float(rates[i]) if i < len(rates) else float(full.get("effective_charge_per_unit", 0) or 0)
    else:
        rate = float(full.get("effective_charge_per_unit", 0) or 0)
        for u in range(max(int(full.get("start_unit", 0)), cur_unit), int(full.get("end_unit", 0))):
            out[u] = rate
    return out


def spike_charge_units(spike: Optional[dict], cur_unit: int) -> set[int]:
    """The quarters the spike plan's charge buys in, from now on (as of
    2026.12.6). The low charge plan can't use them too: the battery charges
    once, and its forecast already has the spike charge in it."""
    spike = spike or {}
    if not spike.get("active") or not (spike.get("charge_needed_kwh") or 0) > 0:
        return set()
    return set(range(max(int(spike.get("charge_start_unit", 0)), cur_unit), int(spike.get("charge_end_unit", 0))))


def with_full_charge(forecast: list[float], full: Optional[dict], cur_unit: int, now: datetime) -> list[float]:
    """The forecast with a scheduled / charging full charge's quarters in it
    (as of 2026.10.33): what the low charge plan works from, so it only buys
    what the full charge doesn't already bring in in time - the two never
    buy the same energy twice."""
    adds = full_charge_units(full, cur_unit)
    if not adds:
        return list(forecast)
    hour0 = _hour0_start_unit(cur_unit, now)
    delta = [0.0] * len(forecast)
    for u, kwh in adds.items():
        h = (u - hour0) // 4
        if 0 <= h < len(delta):
            delta[h] += kwh
    out = []
    running = 0.0
    for h, value in enumerate(forecast):
        running += delta[h]
        out.append(value + running if value is not None else value)
    return out


def _best_price_window(
    prices: list[float], search_start: int, search_end: int, units_needed: int, cheapest: bool
) -> int:
    """Sliding-window search for the cheapest (cheapest=True) or priciest
    contiguous `units_needed`-length window starting anywhere in
    [search_start, search_end). Falls back to `search_start` if the window
    doesn't fit. Direct port of the sub_ns / best_start pattern reused by
    every planning engine's own window search.
    """
    window_len = search_end - search_start
    if window_len <= units_needed:
        return search_start
    best_start = search_start
    best_sum: Optional[float] = None
    for s in range(search_start, search_end - units_needed + 1):
        window_sum = sum(prices[s : s + units_needed])
        if best_sum is None or (window_sum < best_sum if cheapest else window_sum > best_sum):
            best_sum = window_sum
            best_start = s
    return best_start


def _rate_window(
    target_kwh: float,
    rates: list[float],
    buy: list[float],
    sell: list[float],
    search_start: int,
    search_end: int,
    import_per_unit,
    charge_efficiency: float = 1.0,
    allowed=None,
    fits=None,
) -> Optional[tuple[int, int]]:
    """The cheapest contiguous charge window [start, end) inside
    [search_start, search_end) whose per-unit `rates` (what the grid really
    adds to the battery each quarter - forecasting.grid_charge_rates) add up
    to `target_kwh` (as of 2026.10.4). A quarter where the sun already fills
    the battery's max charge speed adds nothing, so a window has to be
    longer - or lie elsewhere - to deliver the same energy.

    Cost: the grid energy bought at the buy price, minus what's sent straight
    back (bought while the battery couldn't take it) at the sell price. Ties
    go to the shorter, then the earlier window. `allowed(unit)` can rule out
    quarters (a window can't run through one); `fits(start, end)` windows
    (e.g. the battery would already be full by then, or reach 100% later, so
    the amount can't go in). None if nothing fits.

    `import_per_unit`: what the grid imports per quarter while charging -
    one number, or a list per quarter (as of 2026.11.25, see
    forecasting.grid_charge_imports)."""
    ce = charge_efficiency if charge_efficiency > 0 else 1.0
    n = min(search_end, len(buy), len(rates))
    best = None
    for start in range(max(search_start, 0), n):
        total = cost = 0.0
        end = start
        while end < n and total < target_kwh - 1e-9:
            if allowed is not None and not allowed(end):
                break
            rate = rates[end]
            total += rate
            imp = _import_at(import_per_unit, end)
            waste = max(imp - rate / ce, 0.0)
            cost += buy[end] * imp - (sell[end] if end < len(sell) else buy[end]) * waste
            end += 1
        if end > start and total >= target_kwh - 1e-9 and (fits is None or fits(start, end)):
            key = (round(cost, 6), end - start, start)
            if best is None or key < best[0]:
                best = (key, start, end)
    return (best[1], best[2]) if best else None


def _rate_window_from(target_kwh: float, rates: list[float], start: int, max_units: int = 96) -> tuple[int, int]:
    """Fallback when no window fits before the deadline: from `start`, as
    long as it takes to deliver `target_kwh` (at most `max_units`)."""
    total = 0.0
    end = start
    while end < len(rates) and end - start < max_units and total < target_kwh - 1e-9:
        total += rates[end]
        end += 1
    return start, max(end, start + 1)


def _place_rate_charge(
    target_kwh: float,
    rates: list[float],
    buy: list[float],
    sell: list[float],
    cur_unit: int,
    search_end: int,
    now: datetime,
    forecast: list[float],
    battery_now_kwh: float,
    upper_limit_kwh: float,
    charge_speed_kw: float,
    charge_efficiency: float,
) -> dict:
    """Window, length and stop level for a charge of `target_kwh` on top of
    the forecast, with the grid's real per-quarter `rates` (as of 2026.10.4).
    The stop level is the forecast level at the window's end plus the
    amount (at most 100%): the sun shining during the window no longer
    counts toward the amount bought - it was in the forecast already."""
    hour0 = _hour0_start_unit(cur_unit, now)

    def fits(start: int, end: int) -> bool:
        # the amount has to fit on top of the forecast: at the window's end,
        # and at any later peak (a charge lifts every hour after it - but not
        # a peak before it, like this afternoon's when charging tonight)
        if _level_at(forecast, battery_now_kwh, cur_unit, hour0, end) + target_kwh > upper_limit_kwh + 0.01:
            return False
        later = forecast[max((start - hour0) // 4, 0):]
        return not later or max(later) + target_kwh <= upper_limit_kwh + 0.01

    window = (
        _rate_window(target_kwh, rates, buy, sell, cur_unit, search_end, charge_speed_kw / 4, charge_efficiency, None, fits)
        or _rate_window(target_kwh, rates, buy, sell, cur_unit, search_end, charge_speed_kw / 4, charge_efficiency)
        or _rate_window_from(target_kwh, rates, cur_unit)
    )
    start, end = window
    units = max(end - start, 1)
    level_end = _level_at(forecast, battery_now_kwh, cur_unit, hour0, start + units)
    return {
        "start_unit": start,
        "end_unit": start + units,
        "units_needed": units,
        "effective_charge_per_unit": round(target_kwh / units, 4),
        "grid_rates": [round(r, 4) for r in rates[start : start + units]],
        "target_energy_kwh": round(min(level_end + target_kwh, upper_limit_kwh), 3),
    }


def _floor_at(floor_kwh: float, floor_by_hour: Optional[list[float]], h: int) -> float:
    """The hard floor at the end of forecast hour h: the minimum, or the
    emergency reserve where that asks for more (as of 2026.12.14)"""
    if floor_by_hour and h < len(floor_by_hour):
        return max(floor_kwh, floor_by_hour[h])
    return floor_kwh


def _later_dips(
    forecast: list[float],
    start_h: int,
    level: float,
    floor_kwh: Optional[float],
    first_kwh: float,
    first_hard_kwh: float,
    hour0_unit: int,
    floor_by_hour: Optional[list[float]] = None,
) -> tuple[float, list[tuple[int, float, bool]]]:
    """The dips after the first one up to the end of the horizon (as of
    2026.10.19): a charge's goal is the LOWEST point of the planning
    horizon at the low threshold + Safety buffer, not just the first dip -
    so the battery is kept higher all along (more left in a power cut),
    and a later dip can be bought in a cheaper valley because the level is
    already higher. Cumulative requirements (deadline unit, kWh in by then,
    hard) for _schedule_charge: the band part soft (only what fits under
    100% before it - the cap the scheduler applies), a part below
    `floor_kwh` hard. Returns (the total, the requirements)."""
    soft_env = first_kwh
    hard_env = first_hard_kwh
    out: list[tuple[int, float, bool]] = []
    for h in range(start_h, len(forecast)):
        deadline = hour0_unit + 4 * (h + 1)
        if floor_kwh is not None and _floor_at(floor_kwh, floor_by_hour, h) - forecast[h] > hard_env + 1e-6:
            hard_env = _floor_at(floor_kwh, floor_by_hour, h) - forecast[h]
            out.append((deadline, round(hard_env, 4), True))
        if level - forecast[h] > soft_env + 1e-6:
            soft_env = level - forecast[h]
            out.append((deadline, round(soft_env, 4), False))
    return round(max(soft_env, first_kwh), 3), out


def _schedule_charge(
    requirements: list[tuple[int, float, bool]],
    rates: list[float],
    buy: list[float],
    sell: list[float],
    cur_unit: int,
    last_unit: int,
    import_per_unit,
    charge_efficiency: float,
    min_block_units: int,
    base: list[float],
    hour0_unit: int,
    cap_kwh: float,
    hold_rates: Optional[list[float]] = None,
    hold_factor: float = 1.0,
    holds_out: Optional[list[int]] = None,
    deficit: bool = False,
    price_ref: Optional[float] = None,
    later_max: "Optional[float | Callable[[int, int], Optional[float]]]" = None,
    blocked_units: Optional[set[int]] = None,
    spare_units: Optional[dict[int, float]] = None,
) -> list[int]:
    """The cheapest quarters to charge in (as of 2026.10.6), possibly split
    over several blocks, each part of the amount bought before it's needed.

    `requirements` are (deadline unit, kWh that must be in by then, hard):
    cumulative, so a dip that deepens over two days asks for a little by
    tonight and the rest by the day after - each part goes into the
    cheapest quarter before its own deadline, not all of it before the
    first one. Every part goes where every later forecast hour stays under
    `cap_kwh` if it can; a hard requirement is met however it must (over
    100% if nothing fits, and - if nothing is left before its deadline - in
    the first free quarters after it); a soft one is simply left out.

    Needed after `last_unit` (prices not known yet): up to 2026.10.39 a hard
    part was left for when the prices come in - a battery that only drains
    for days (little sun) then got just enough each day to reach midnight.
    As of 2026.10.40 it's a soft part due by the end of the known prices:
    what fits under `cap_kwh` goes in now. Soft parts only go in quarters at
    most the average buy price of the known quarters, so a charge is never
    stretched into the expensive hours for them.

    `later_max` (as of 2026.12.5, only while tomorrow's prices aren't
    known): a part needed after the known prices is only bought in quarters
    cheaper than this - the cheapest quarter of the last known hour, the
    estimate for the night after it (prices usually run on from there, and
    a block up to midnight simply carries on after it). The rest waits for
    the prices. With a price forecast (as of 2026.12.16) it's a function
    (quarters after the known prices, quarters of charging) -> that limit
    (price_forecast.limit).

    `rates`: what the grid really adds per quarter (grid_charge_rates);
    cost per kWh = (bought - sent straight back) / added. `import_per_unit`
    is what's bought per quarter: one number, or per quarter (as of
    2026.11.25: at night with the night limit only what the battery and the
    house take - before, the full charge speed was counted as bought there
    too and the rest as sent back, which with the buy price incl. tax and
    the sell price without made every night quarter look far dearer). Blocks shorter
    than `min_block_units` are lengthened into their cheapest neighbours,
    then quarters no requirement needs any more are trimmed off the ends
    (never below that length). Returns the chosen units, sorted.

    `hold_rates` (as of 2026.10.41, the house from the grid at low prices):
    per quarter what the battery would give the house (battery side) - a
    quarter the house is taken from the grid instead "delivers" that much
    at buy x `hold_factor` (the discharge efficiency) per kWh, against
    buy / charge efficiency for a charge: both go in the same cheapest-first
    choice, a quarter is one or the other (a charge covers the house
    anyway), held quarters have no minimum length. They're put in
    `holds_out`.

    `deficit` (as of 2026.11.40): the sun alone doesn't fill the battery
    (solar mode deficit) - see the last step, the cheap quarters taken from
    the grid on price alone.

    `blocked_units` (as of 2026.12.6): quarters another plan already
    charges in (the spike plan's charge) - never chosen here, for a charge
    nor the house from the grid; their prices still count for the soft
    parts' and the house-from-the-grid limits.

    `spare_units` (as of 2026.12.8): quarters another plan charges in that
    the forecast `base` already has ({unit: kWh}, the full charge) - they
    count as a planned charge between a quarter from the grid and the hour
    the battery is full, like the plan's own: that charge then simply
    stops sooner."""
    ce = charge_efficiency if charge_efficiency > 0 else 1.0
    blocked = set(blocked_units or ())
    judged = rates
    if blocked:
        rates = [0.0 if u in blocked else r for u, r in enumerate(rates)]
    n = min(last_unit, len(rates), len(buy))
    chosen: set[int] = set()
    held: set[int] = set()
    # what the battery would give the house per quarter, as long as the rates
    hrates = list(hold_rates or [])[: len(rates)] + [0.0] * max(len(rates) - len(hold_rates or []), 0)
    if blocked:
        hrates = [0.0 if u in blocked else r for u, r in enumerate(hrates)]
    added = [0.0] * len(base)

    def hrate(u: int) -> float:
        return hrates[u]

    def hold_cost(u: int) -> float:
        return buy[u] * hold_factor

    def cost(u: int) -> float:
        rate = rates[u]
        imp = _import_at(import_per_unit, u)
        waste = max(imp - rate / ce, 0.0)
        price_sell = sell[u] if u < len(sell) else buy[u]
        return (buy[u] * imp - price_sell * waste) / rate

    def hour_of(u: int) -> int:
        return max((u - hour0_unit) // 4, 0)

    # the highest level from each hour on (base + what's planned), kept up
    # to date on every change (as of 2026.10.44): "does it fit under the cap
    # in every later hour" is then one comparison instead of a loop over the
    # hours for each candidate quarter - the bulk of a cycle's time before
    suffix_max: list[float] = []

    def refresh() -> None:
        nonlocal suffix_max
        out = [0.0] * len(base)
        m = -math.inf
        for h in range(len(base) - 1, -1, -1):
            m = max(m, base[h] + added[h])
            out[h] = m
        suffix_max = out

    def capped_levels(extra_u: Optional[int] = None, extra: float = 0.0) -> list[float]:
        # the planned levels per hour, never above `cap_kwh` (as of
        # 2026.11.40): a charge or the sun that would go over the top stops
        # at it, every later hour follows from there
        out: list[float] = []
        prev_raw = prev_lvl = 0.0
        eh = hour_of(extra_u) if extra_u is not None else len(base)
        for h in range(len(base)):
            raw = base[h] + added[h] + (extra if h >= eh else 0.0)
            lvl = min(raw if h == 0 else prev_lvl + (raw - prev_raw), cap_kwh)
            out.append(lvl)
            prev_raw, prev_lvl = raw, lvl
        return out

    def fits(u: int, amount: Optional[float] = None) -> bool:
        a = rates[u] if amount is None else amount
        h = hour_of(u)
        return not base or h >= len(base) or suffix_max[h] + a <= cap_kwh + 0.01

    def shift(u: int, amount: float) -> None:
        for h in range(hour_of(u), len(added)):
            added[h] += amount
        if base:
            refresh()

    def take(u: int) -> None:
        chosen.add(u)
        shift(u, rates[u])

    def drop(u: int) -> None:
        chosen.discard(u)
        shift(u, -rates[u])

    def hold(u: int) -> None:
        held.add(u)
        shift(u, hrate(u))

    def unhold(u: int) -> None:
        held.discard(u)
        shift(u, -hrate(u))

    if base:
        refresh()

    def delivered_before(units: set[int], deadline: int, holds: Optional[set[int]] = None) -> float:
        hs = held if holds is None else holds
        return sum(rates[u] for u in units if u < deadline) + sum(hrate(u) for u in hs if u < deadline)

    # the cheaper part of the known quarters - at most their average buy
    # price: where soft parts may go (2026.10.40)
    known = [buy[u] for u in range(cur_unit, n) if judged[u] > 1e-6]
    soft_max = known_mean = sum(known) / len(known) if known else math.inf
    # the house from the grid only below the lowest known price after the
    # losses of putting energy in and taking it out again (2026.10.41):
    # above it, a charge at that lowest price would be cheaper
    hold_max = (min(known) / (ce * hold_factor) if known and hold_factor > 0 else math.inf)
    # the reference price of the last week (as of 2026.11.50), only passed
    # while tomorrow's prices aren't known: on a dear day "the cheapest
    # quarter left today" is itself dear - then the house from the grid only
    # below what a charge usually costs (after the losses), and soft parts
    # only bought at most at that price. Hard parts are not held back.
    if price_ref is not None:
        soft_max = min(soft_max, price_ref)
        if hold_factor > 0:
            hold_max = min(hold_max, price_ref / (ce * hold_factor))

    soft_top = soft_max
    met: list[tuple[int, float, bool]] = []
    for deadline, need, hard in sorted(requirements):
        later, needed_at = deadline > n, deadline
        if deadline > n:
            # needed after the known prices: bought now where it fits and is
            # cheap, the rest when the prices come in (as of 2026.10.40)
            hard = False
            deadline = n
        # what's needed after them only below the estimate for the night
        # after them (2026.12.5): an equal price after midnight is as good
        part_max = soft_max
        if later and callable(later_max):
            # a price forecast (as of 2026.12.16): at most what charging for it
            # after the known prices is expected to cost, before it's needed
            rate = max(rates[cur_unit:n], default=0.0)
            missing = max(need - delivered_before(chosen, deadline), 0.0)
            expected = later_max(needed_at - n, math.ceil(missing / rate) if rate > 1e-6 else 4)
            part_max = known_mean if expected is None else min(known_mean, expected - 1e-6)
            soft_top = max(soft_top, part_max)
        elif later and later_max is not None:
            part_max = min(soft_max, later_max - 1e-6)
        # what's in by the deadline, kept up to date as quarters are chosen
        # (as of 2026.10.44 - summed again on every step before)
        got = delivered_before(chosen, deadline)
        while got < need - 1e-6:
            free = [u for u in range(cur_unit, min(deadline, n))
                    if u not in chosen and u not in held and rates[u] > 1e-6]
            # where it fits under 100% (so a long drain is bought bit by bit,
            # not all at once); a hard need that can't fit anywhere goes in
            # anyway
            options = [u for u in free if fits(u) and (hard or buy[u] <= part_max + 1e-9)] or (free if hard else [])
            # the house from the grid instead of the battery (2026.10.41) -
            # for a hard part in any quarter before its deadline (as of
            # 2026.11.33): hold_max compares with the lowest
            # price of ALL known quarters, but a floor that has to be met by
            # 09:00 can only be met before it - there the house from the
            # grid (buy x de) always beats a charge in the same quarter
            # (buy / ce). Up to then a battery about to hit the floor before
            # the cheap hours was charged in the morning peak instead of the
            # house being taken from the grid until the prices dropped.
            hold_options = [u for u in range(cur_unit, min(deadline, n))
                            if hrates[u] > 1e-6 and u not in chosen and u not in held
                            and (hard or buy[u] <= hold_max + 1e-9)
                            and fits(u, hrates[u]) and (hard or buy[u] <= part_max + 1e-9)] if hold_rates else []
            # a quarter the house is already taken from the grid in can still
            # become a charge: what it adds on top, at what that costs extra
            upgrades = [u for u in held if cur_unit <= u < min(deadline, n) and rates[u] > hrate(u) + 1e-6
                        and fits(u, rates[u] - hrate(u)) and (hard or buy[u] <= part_max + 1e-9)]
            if options or hold_options or upgrades:
                # cheapest per kWh into the battery; equal cost: the house
                # from the grid first (no losses), then next to a quarter
                # already taken (fewer blocks)
                cands = [(round(cost(u), 6), 1, 0 if (u - 1 in chosen or u + 1 in chosen) else 1, u, "charge") for u in options]
                cands += [(round(hold_cost(u), 6), 0, 0, u, "hold") for u in hold_options]
                cands += [(round((cost(u) * rates[u] - hold_cost(u) * hrate(u)) / (rates[u] - hrate(u)), 6), 1, 0, u, "up")
                          for u in upgrades]
                best = min(cands)
                u = best[3]
                if best[4] == "hold":
                    hold(u)
                    got += hrate(u)
                elif best[4] == "up":
                    unhold(u)
                    take(u)
                    got += rates[u] - hrate(u)
                else:
                    take(u)
                    got += rates[u]
                continue
            if hard:
                # too late to make it all before the deadline: the rest as
                # soon as possible after it
                short = need - delivered_before(chosen, deadline)
                for u in range(cur_unit, n):
                    if short <= 1e-6:
                        break
                    if u not in chosen and u not in held and rates[u] > 1e-6:
                        take(u)
                        short -= rates[u]
            break
        got = delivered_before(chosen, deadline)
        # what was reached by each deadline is kept when trimming (also a
        # hard need that was only partly in time - all of that counts)
        met.append((deadline, min(need, got), hard))
        # (as of 2026.10.19 a soft part that doesn't fit no longer stops the
        # later requirements: they're cumulative, so a later dip still gets
        # what fits before it - and a later hard floor breach is still met)

    def runs(units: set[int]) -> list[list[int]]:
        out: list[list[int]] = []
        for u in sorted(units):
            if out and u == out[-1][-1] + 1:
                out[-1].append(u)
            else:
                out.append([u])
        return out

    def hard_needs(units: set[int]) -> bool:
        return any(delivered_before(units, d) < v - 1e-6 for d, v, h in met if h)

    # lengthen blocks that are too short
    for _ in range(len(rates)):
        short = [r for r in runs(chosen) if len(r) < min_block_units]
        if not short:
            break
        grown = False
        for run in short:
            if not set(run) <= chosen:
                continue
            # (a neighbour the house is taken from the grid in becomes part
            # of the charge, as of 2026.10.41)
            options = [u for u in (run[0] - 1, run[-1] + 1) if cur_unit <= u < n and u not in chosen]
            if not options:
                continue
            fitting = [u for u in options if rates[u] > 1e-6 and fits(u)] or options
            pick = min(fitting, key=lambda u: (round(cost(u), 6) if rates[u] > 1e-6 else 1e9, u))
            if buy[pick] > soft_top + 1e-9 and not hard_needs(chosen - set(run)):
                # only soft parts in it and lengthening it would reach into
                # the dearer quarters: left out instead (as of 2026.10.40)
                for u in run:
                    drop(u)
            else:
                if pick in held:
                    unhold(pick)
                take(pick)
            grown = True
        if not grown:
            break
    # what the soft parts still get after that is what's kept when trimming
    met = [(d, v if h else min(v, delivered_before(chosen, d)), h) for d, v, h in met]

    # trim what's no longer needed off the ends of blocks
    def still_met(units: set[int]) -> bool:
        return all(delivered_before(units, d) >= need - 1e-6 for d, need, _ in met)

    def unit_cost(u: int) -> float:
        return cost(u) if rates[u] > 1e-6 else 1e9

    def paid(u: int) -> float:
        # what a quarter costs in money (bought minus sent straight back)
        rate = rates[u]
        imp = _import_at(import_per_unit, u)
        waste = max(imp - rate / ce, 0.0)
        price_sell = sell[u] if u < len(sell) else buy[u]
        return buy[u] * imp - price_sell * waste

    def pieces(units: set[int], whole: bool) -> list[list[int]]:
        out: list[list[int]] = []
        for run in runs(units):
            if len(run) > min_block_units:
                out += [[run[0]], [run[-1]]]
            if whole:
                out.append(run)
        return out

    def trim(units: set[int], rank, whole: bool = True) -> set[int]:
        units = set(units)
        while True:
            for us in sorted(pieces(units, whole), key=rank):
                if still_met(units - set(us)):
                    units -= set(us)
                    break
            else:
                return units

    def whole_blocks_first(units: set[int]) -> set[int]:
        # (the only way up to 2026.10.32) whole blocks, most expensive
        # first, then the end quarters
        units = set(units)
        for run in sorted(runs(units), key=lambda r: -sum(unit_cost(u) for u in r) / len(r)):
            if still_met(units - set(run)):
                units -= set(run)
        return trim(units, lambda us: -unit_cost(us[0]), whole=False)

    # Three ways to drop what no requirement needs any more; the cheapest
    # result is kept (as of 2026.10.32). Up to then only whole blocks first:
    # a cheap short block could go while the expensive quarters added to
    # lengthen other blocks stayed (live: the day's cheapest quarter, 10:45
    # at 0.01, dropped and 15:45 at 0.23 kept).
    options = [
        whole_blocks_first(chosen),
        # the most expensive piece (per kWh) first
        trim(chosen, lambda us: -sum(unit_cost(u) for u in us) / len(us)),
        # the piece that saves the most money first
        trim(chosen, lambda us: -sum(paid(u) for u in us)),
    ]
    chosen = min(options, key=lambda us: (round(sum(paid(u) for u in us), 6), len(runs(us)), len(us)))
    # held quarters no requirement needs any more go too, the dearest first
    for u in sorted(held, key=lambda u: -hold_cost(u)):
        if all(delivered_before(chosen, d, held - {u}) >= need - 1e-6 for d, need, _ in met):
            held.discard(u)
    # as of 2026.11.16: with a shortfall to plan for, every quarter at or below
    # the price limit is taken from the grid too - also where no requirement
    # needs it and where the sun is forecast to cover the house (0 kWh there)
    # - as long as the battery stays under the top in every later hour: an
    # unplanned load (a washing machine, a peak) or less sun than forecast
    # then comes from the grid at that low price instead of out of the
    # battery; a real surplus still charges it (the setpoint loop keeps the
    # battery at 0 W). The cheapest first.
    if hold_rates and met:
        added[:] = [0.0] * len(added)
        for u in chosen:
            for h in range(hour_of(u), len(added)):
                added[h] += rates[u]
        for u in held:
            for h in range(hour_of(u), len(added)):
                added[h] += hrate(u)
        if base:
            refresh()
        # with a deficit (as of 2026.11.40): what a planned charge already
        # fills up to 100% doesn't count twice - the battery stops at the top,
        # the charge at its target - so the levels are followed capped; and a
        # quarter after which the battery does reach the top still goes from
        # the grid when a planned charge lies between it and that hour: the
        # charge then simply needs less. Without one in between, what's kept
        # in the battery would go to the grid later (no grid use there).
        spare = {c: rates[c] for c in chosen}
        for c, kwh in (spare_units or {}).items():
            if c >= cur_unit and c not in spare:
                spare[c] = float(kwh)
        for u in sorted(range(cur_unit, n), key=lambda u: (buy[u], u)):
            if u in chosen or u in held or u in blocked or buy[u] > hold_max + 1e-9:
                continue
            if fits(u, hrate(u)):
                hold(u)
            elif deficit and base:
                full_h = _first_full_hour(capped_levels(u, hrate(u)), hour_of(u), cap_kwh)
                if full_h is None:
                    hold(u)
                    continue
                need = hrate(u)
                between = [c for c in sorted(spare) if c > u and hour_of(c) <= full_h and spare[c] > 1e-6]
                if between and sum(spare[c] for c in between) >= need - 1e-6:
                    for c in reversed(between):
                        take_off = min(spare[c], need)
                        spare[c] -= take_off
                        need -= take_off
                        if need <= 1e-6:
                            break
                    hold(u)
    if holds_out is not None:
        holds_out.extend(sorted(held))
    return sorted(chosen)


def _first_full_hour(levels: list[float], from_hour: int, cap_kwh: float) -> Optional[int]:
    """The first hour from `from_hour` on the (capped) levels are at the
    top, None if they never get there (as of 2026.11.40)."""
    for h in range(max(from_hour, 0), len(levels)):
        if levels[h] >= cap_kwh - 0.005:
            return h
    return None


def _charge_blocks(
    units: list[int],
    rates: list[float],
    total_kwh: float,
    base: list[float],
    battery_now_kwh: float,
    cur_unit: int,
    hour0_unit: int,
    cap_kwh: float,
    holds: Optional[dict[int, float]] = None,
    floor_kwh: Optional[float] = None,
    sun_extra: Optional[list[float]] = None,
) -> list[dict]:
    """The chosen quarters as blocks: [{start_unit, end_unit, kwh,
    target_level_kwh, rates}] - kwh what the grid adds in the block (the
    last one only up to `total_kwh`), target_level_kwh the battery level it
    stops at: the forecast level at its end plus everything planned up to
    and including it (at most `cap_kwh`).

    As of 2026.11.46 (with `floor_kwh` given): when the sun after a block -
    before the next one starts - would take the battery over `cap_kwh`, the
    block stops that much lower. It keeps its quarters (and so its minimum
    length) but stops earlier on its level; the sun then fills it to the top
    instead of going to the grid. Never lower than what keeps every hour in
    between at `floor_kwh` or above (the callers: the threshold plus the
    Safety buffer, so the buffer before the sun stays). Before, a block lengthened to the
    minimum length (or one in a sunny hour) bought what the sun after it
    then sent to the grid.

    `sun_extra` (as of 2026.11.47): per forecast hour how much more sun
    the high side of the solar forecast (p90) gives than the forecast
    itself - counted on top for that check, so a block before the sun
    leaves room for a sunny afternoon. The floor check stays on the
    forecast itself. A later block only ends the hours looked at when it
    still has room to fill (as of 2026.11.47; before, any later block did,
    also one starting while the battery was already full)."""
    blocks: list[dict] = []
    cumulative = 0.0
    for u in units:
        if blocks and u == blocks[-1]["end_unit"]:
            blocks[-1]["end_unit"] = u + 1
            blocks[-1]["rates"].append(round(rates[u], 4))
        else:
            blocks.append({"start_unit": u, "end_unit": u + 1, "rates": [round(rates[u], 4)]})
    out = []
    for i, block in enumerate(blocks):
        energy = min(sum(block["rates"]), max(total_kwh - cumulative, 0.0))
        level_end = _level_at(base, battery_now_kwh, cur_unit, hour0_unit, block["end_unit"])
        # the house from the grid before it (as of 2026.10.41) keeps that much in
        held = sum(k for u, k in (holds or {}).items() if u < block["end_unit"])
        if floor_kwh is not None and base and math.isfinite(cap_kwh) and energy > 0:
            energy -= _sun_overflow_after(
                base, hour0_unit, block["end_unit"], [b["start_unit"] for b in blocks[i + 1:]],
                level_end + cumulative + energy + held, cumulative + energy,
                holds, cap_kwh, floor_kwh, energy, sun_extra,
            )
        cumulative += energy
        block["kwh"] = round(energy, 3)
        block["target_level_kwh"] = round(min(level_end + cumulative + held, cap_kwh), 3)
        if energy > 1e-6:
            out.append(block)
    return out


def _sun_overflow_after(
    base: list[float],
    hour0_unit: int,
    end_unit: int,
    later_starts: list[int],
    level_end: float,
    planned: float,
    holds: Optional[dict[int, float]],
    cap_kwh: float,
    floor_kwh: float,
    energy: float,
    sun_extra: Optional[list[float]] = None,
) -> float:
    """How much less a charge block should put in (2026.11.46): what the
    forecast after it would take over `cap_kwh` (the sun) before a later
    block that still has room to fill (2026.11.47: one starting while the
    battery is already at the top can't make room, the hours go on past
    it), at most its own `energy`, and never so much that an hour in
    between (before that peak) drops under `floor_kwh`. `level_end` is the
    level the block stops at (uncapped), `planned` what all blocks up to it
    add on top of `base`. `sun_extra` (2026.11.47): per hour the extra sun
    of the high side of the forecast, added up from the block's end for
    the peak (not for the floor check)."""
    first_h = max((end_unit - hour0_unit) // 4, 0)
    starts = {max((u - hour0_unit) // 4, 0) for u in later_starts}
    peak = level_end
    lowest = level_end
    lowest_before_peak = level_end
    extra = 0.0
    prev = level_end
    for h in range(first_h, len(base)):
        if h in starts and prev - max(peak - cap_kwh, 0.0) < cap_kwh - 0.01:
            # a later block starts here with room left: it fills from here
            break
        h_end = hour0_unit + 4 * (h + 1)
        held = sum(k for u, k in (holds or {}).items() if u < h_end)
        lvl = base[h] + planned + held
        if sun_extra is not None and h < len(sun_extra):
            extra += max(sun_extra[h] or 0.0, 0.0)
        if lvl + extra > peak:
            peak = lvl + extra
            lowest_before_peak = lowest
        lowest = min(lowest, lvl)
        prev = lvl + extra
    over = peak - cap_kwh
    if over <= 0.01:
        return 0.0
    room = max(lowest_before_peak - floor_kwh, 0.0)
    return max(min(over, energy, room), 0.0)


# a quarter the forecast has solar covering the house (nothing to save),
# between two grid quarters at most this many quarters apart, is taken from
# the grid too (as of 2026.10.41): a 15-minute average can hide a peak above
# the sun - the battery stays at 0 W meanwhile, a real surplus still goes in
GRID_USE_GAP_UNITS = 4


def _grid_use_fields(holds: list[int], hold_rates: Optional[list[float]]) -> dict:
    """The plan fields for the quarters the house is taken from the grid
    (as of 2026.10.41): grid_units, grid_unit_kwh (battery side), grid_kwh.
    Short solar gaps between them come along at 0 kWh."""
    if not holds or not hold_rates:
        return {}
    units = sorted(holds)
    filled = list(units)
    for a, b in zip(units, units[1:]):
        gap = range(a + 1, b)
        if 0 < len(gap) <= GRID_USE_GAP_UNITS and all((hold_rates[g] if g < len(hold_rates) else 0.0) <= 1e-6 for g in gap):
            filled += list(gap)
    filled.sort()
    held = set(units)
    kwh = [round(hold_rates[u], 4) if u in held else 0.0 for u in filled]
    return {"grid_units": filled, "grid_unit_kwh": kwh, "grid_kwh": round(sum(kwh), 3)}


def _blocks_plan(blocks: list[dict], total_kwh: float) -> dict:
    """The plan fields for a block schedule: the first block is the plan's
    own window (start_unit/end_unit, what the status and the stop follow);
    the rest are listed in `blocks` and planned again once it's done."""
    first = blocks[0]
    units = first["end_unit"] - first["start_unit"]
    return {
        "start_unit": first["start_unit"],
        "end_unit": first["end_unit"],
        "units_needed": units,
        "block_kwh": first["kwh"],
        "effective_charge_per_unit": round(first["kwh"] / units, 4),
        "grid_rates": first["rates"],
        "target_energy_kwh": first["target_level_kwh"],
        "planned_kwh": round(sum(b["kwh"] for b in blocks), 3),
        "blocks": [
            {k: b[k] for k in ("start_unit", "end_unit", "kwh", "target_level_kwh", "rates")} for b in blocks
        ],
    }


def _extend_flat_price_window(
    prices: list[float],
    start: int,
    end: int,
    min_start: int,
    max_end: Optional[int] = None,
    tolerance_relative: float = 0.08,
    tolerance_absolute: float = 0.02,
) -> tuple[int, int]:
    """Grows a [start, end) price window outward, one 15-minute unit at a
    time on each side independently, for as long as the next adjacent
    unit's price stays within tolerance of the window's own current
    average price - either within `tolerance_relative` (8%) of it, or
    within `tolerance_absolute` (EUR 0.02), whichever is easier to satisfy.

    Mirrors the houseboat charge system's "extend into a flat-priced
    block" behavior (see claude/houseboat handoff notes): once a cheap
    window is found, it's fine to charge longer than the minimum computed
    duration if the surrounding price is basically the same, rather than
    always stopping exactly at that minimum. `min_start` prevents growing
    backward past the current unit (can't charge in the past). `max_end`
    is an optional deadline - when set, the rightward extension won't grow
    past it (e.g. a forecasted peak the window needs to finish by); left
    at None (the default) there's no forward bound beyond the price
    array's own length, same as before this parameter existed.
    """
    while start > min_start:
        window_avg = sum(prices[start:end]) / (end - start)
        diff = abs(prices[start - 1] - window_avg)
        if diff <= tolerance_absolute or (window_avg > 0 and diff / window_avg <= tolerance_relative):
            start -= 1
        else:
            break
    while end < len(prices) and (max_end is None or end < max_end):
        window_avg = sum(prices[start:end]) / (end - start)
        diff = abs(prices[end] - window_avg)
        if diff <= tolerance_absolute or (window_avg > 0 and diff / window_avg <= tolerance_relative):
            end += 1
        else:
            break
    return start, end


# ---------------------------------------------------------------------------
# Negative price plan
# ---------------------------------------------------------------------------
def compute_negative_price_plan(
    prev: Optional[dict],
    cur_unit: int,
    now: datetime,
    all_price: list[float],
    threshold: float,
    battery_forecast: list[float],
    discharge_speed_kw: float,
    negative_price_charge_speed_kw: float,
    low_threshold_kwh: float,
    high_threshold_kwh: float,
    buy_price: Optional[list[float]] = None,
    charge_efficiency: float = 1.0,
    discharge_efficiency: float = 1.0,
    replan: bool = False,
    charge_rates: Optional[list[float]] = None,
    max_discharge_kw: Optional[float] = None,
    usage: Optional[list[float]] = None,
    floor_by_hour: Optional[list[float]] = None,
) -> dict:
    """`all_price` is the sell price, `buy_price` what buying costs (price
    + transport, as of v0.4.0; defaults to all_price). Charging is a buy:
    it triggers on the BUY price being below the threshold. Making room
    beforehand is a sale: its window is picked by the sell price.

    `charge_efficiency` / `discharge_efficiency` (0-1, as of v0.4.3): what
    reaches the battery per kWh charged, and what the battery has to
    deliver per kWh taken out (/ efficiency) - every per-unit rate is on
    the battery side, like the forecast it's compared with.

    Only a window that's running is kept as it is (as of v0.5.12): the
    pre-discharge that makes room, and the charge itself. Before, between
    and after them the plan is worked out again every cycle from the live
    battery level, so a different SOC than forecast (more usage, less
    solar) resizes or moves what's still ahead. Up to v0.5.11 the whole
    plan was fixed from the moment it was found until its charge ended.
    `replan` (a setting changed): not even a running window is kept.

    `floor_by_hour` (as of 2026.12.22): the emergency reserve per forecast
    hour. The sale beforehand leaves in every hour until the charge what
    that hour asks for - with the sun about to take over that's little."""
    prev = prev or {"active": False}
    if not replan and prev.get("active") and (
        prev.get("discharge_start_unit", -1) <= cur_unit < prev.get("discharge_end_unit", -1)
        or prev.get("charge_start_unit", -1) <= cur_unit < prev.get("charge_end_unit", -1)
    ):
        return prev
    buy = buy_price if buy_price is not None else all_price

    forecast = battery_forecast
    upper_limit = high_threshold_kwh

    start = None
    for i in range(cur_unit, len(buy)):
        if buy[i] < threshold:
            start = i
            break
    if start is None:
        return {"active": False}

    end_idx = start
    for _ in range(96):
        if (end_idx + 1) < len(buy) and buy[end_idx + 1] < threshold:
            end_idx += 1
    charge_start = start
    charge_end = end_idx + 1
    units = charge_end - charge_start

    charge_per_unit = (negative_price_charge_speed_kw / 4) * charge_efficiency
    if charge_rates is not None and units > 0:
        # As of 2026.10.4: what the grid can really add in the window, the
        # max charge speed minus the sun already charging (`charge_rates`,
        # at the negative price charge speed).
        charge_per_unit = sum(charge_rates[charge_start:charge_end]) / units
    raw_potential_kwh = round(units * charge_per_unit, 2)

    hour0_start_unit = _hour0_start_unit(cur_unit, now)
    hour_index_start = min(max((charge_start - cur_unit) // 4, 0), len(forecast) - 1) if forecast else 0
    level_at_start = float(forecast[hour_index_start]) if forecast else 0.0
    headroom_available = max(upper_limit - level_at_start, 0)
    discharge_needed_kwh = max(raw_potential_kwh - headroom_available, 0)

    pre_vals = []
    for h in range(len(forecast)):
        hs = hour0_start_unit + (h * 4)
        he = hs + 4
        if he > cur_unit and hs < charge_start:
            pre_vals.append(forecast[h] - _floor_at(low_threshold_kwh, floor_by_hour, h))
    room = min(pre_vals) if pre_vals else level_at_start - _floor_at(low_threshold_kwh, floor_by_hour, hour_index_start)
    max_safe_discharge_kwh = max(room, 0)

    # The discharge speed is a grid setpoint (as of 2026.10.27): the battery
    # delivers the sale plus the house (the forecast already takes the
    # house out), at most its max speed - so the sale itself gets what the
    # max leaves after the house (`usage`: the hours before the charge).
    house_per_unit = 0.0
    if usage:
        lead = [float(usage[h]) for h in range(len(usage)) if hour0_start_unit + h * 4 < charge_start and usage[h] is not None]
        house_per_unit = sum(lead) / len(lead) / 4 if lead else 0.0
    sale_room = max(_max_per_unit(max_discharge_kw) - house_per_unit, 0.0)
    discharge_per_unit = min(discharge_speed_kw / 4, sale_room) / discharge_efficiency
    if discharge_per_unit > 0:
        discharge_units_needed_raw = max(math.ceil(discharge_needed_kwh / discharge_per_unit), 0)
        discharge_units_by_energy = max(math.floor(max_safe_discharge_kwh / discharge_per_unit), 0)
    else:
        discharge_units_needed_raw = discharge_units_by_energy = 0
    available_lead_units = max(charge_start - cur_unit, 0)
    discharge_units = min(discharge_units_needed_raw, available_lead_units, discharge_units_by_energy)
    actual_discharge_kwh = round(discharge_units * discharge_per_unit, 2)
    achievable_headroom = headroom_available + actual_discharge_kwh
    achievable_charge_kwh = min(raw_potential_kwh, achievable_headroom)

    if discharge_units == 0:
        discharge_start = cur_unit
    else:
        search_end = charge_start - discharge_units
        if search_end <= cur_unit:
            discharge_start = cur_unit
        else:
            discharge_start = _best_price_window(all_price, cur_unit, search_end + discharge_units, discharge_units, cheapest=False)
    discharge_end = discharge_start + discharge_units

    target_after_discharge = round(upper_limit - achievable_charge_kwh, 2)
    export_start_unit = charge_start
    found_export = False
    for h in range(len(forecast)):
        hr_start = hour0_start_unit + (h * 4)
        hr_end = hr_start + 4
        if not found_export and hr_start >= discharge_end and hr_end <= charge_start and forecast[h] > target_after_discharge:
            found_export = True
            export_start_unit = hr_start
    solar_export_start = export_start_unit if found_export else charge_start
    solar_export_end = charge_start

    return {
        "active": True,
        "threshold": threshold,
        "charge_start_unit": charge_start,
        "charge_end_unit": charge_end,
        "charge_units": units,
        "raw_potential_kwh": raw_potential_kwh,
        "achievable_charge_kwh": round(achievable_charge_kwh, 2),
        "level_at_start_kwh": round(level_at_start, 2),
        "headroom_available_kwh": round(headroom_available, 2),
        "target_after_discharge_kwh": target_after_discharge,
        "discharge_needed_kwh": actual_discharge_kwh,
        "capped_by_energy_limit": discharge_units_by_energy < discharge_units_needed_raw,
        "discharge_start_unit": discharge_start,
        "discharge_end_unit": discharge_end,
        "solar_export_start_unit": solar_export_start,
        "solar_export_end_unit": solar_export_end,
        "effective_charge_per_unit": round(charge_per_unit, 4),
        "effective_discharge_per_unit": round(discharge_per_unit, 4),
    }


def compose_forecast_with_negative_price(
    raw: list[float], neg: dict, cur_unit: int, now: datetime, cap: float
) -> list[float]:
    """`cap` is the ceiling the charge phase is not allowed to cross - the
    original hardcoded `33 - 0.01`; here it's passed in as
    `high_threshold_kwh - 0.01` so it scales with the configured battery.
    """
    if not neg.get("active"):
        return list(raw)

    hour0_start_unit = _hour0_start_unit(cur_unit, now)
    values: list[float] = []
    discharge_delta = 0.0
    shift: Optional[float] = None
    for h in range(len(raw)):
        hour_start_unit = hour0_start_unit + (h * 4)
        hour_end_unit = hour_start_unit + 4
        if hour_end_unit <= neg["discharge_start_unit"]:
            values.append(round(raw[h], 2))
        elif hour_start_unit < neg["discharge_end_unit"]:
            overlap = max(min(hour_end_unit, neg["discharge_end_unit"]) - max(hour_start_unit, neg["discharge_start_unit"]), 0)
            discharge_delta -= overlap * neg["effective_discharge_per_unit"]
            values.append(round(raw[h] + discharge_delta, 2))
        elif hour_end_unit <= neg["charge_start_unit"]:
            values.append(round(min(raw[h] + discharge_delta, neg["target_after_discharge_kwh"]), 2))
        elif hour_start_unit < neg["charge_end_unit"]:
            charge_overlap = max(min(hour_end_unit, neg["charge_end_unit"]) - max(hour_start_unit, neg["charge_start_unit"]), 0)
            level_before = values[-1] if values else neg["target_after_discharge_kwh"]
            values.append(round(min(level_before + charge_overlap * neg["effective_charge_per_unit"], cap), 2))
        elif shift is None:
            level_before = values[-1] if values else neg["target_after_discharge_kwh"]
            shift = raw[h] - level_before
            values.append(round(raw[h] - shift, 2))
        else:
            values.append(round(raw[h] - shift, 2))
    return values


# ---------------------------------------------------------------------------
# Spike plan
# ---------------------------------------------------------------------------
def compute_spike_plan(
    prev: Optional[dict],
    cur_unit: int,
    all_price: list[float],
    battery_forecast: list[float],
    usage: list[float],
    low_threshold_kwh: float,
    upper_limit_kwh: float,
    high_threshold_kwh: float,
    spike_margin: float,
    charge_speed_kw: float,
    spike_discharge_speed_kw: float,
    neg_plan: Optional[dict],
    minimum_charge_target_kwh: float,
    buy_price: Optional[list[float]] = None,
    charge_efficiency: float = 1.0,
    discharge_efficiency: float = 1.0,
    replan: bool = False,
    charge_rates: Optional[list[float]] = None,
    max_discharge_kw: Optional[float] = None,
    today_units: int = 96,
    charge_imports: Optional[list[float]] = None,
    spike_floor_kwh: Optional[float] = None,
    usage_margin_frac: float = 0.0,
    min_block_units: int = 1,
    floor_by_hour: Optional[list[float]] = None,
) -> dict:
    """`all_price` is the sell price, `buy_price` what buying costs (price
    + transport, as of v0.4.0; defaults to all_price). The spread is the
    day's highest SELL price minus its lowest BUY price; the charge window
    is picked by buy price, the discharge window (and its price floor, the
    lowest buy price + margin) by sell price. day_min_price is therefore a
    buy price and day_max_price a sell price.

    `charge_efficiency` / `discharge_efficiency` (0-1, as of v0.4.3): what
    reaches the battery per kWh charged, and what the battery has to
    deliver per kWh taken out (/ efficiency) - every per-unit rate is on
    the battery side, like the forecast it's compared with.

    Only a window that's running is kept as it is (as of v0.5.12): the
    cheap charge and the sale in the peak. Between them the plan is worked
    out again every cycle from the live battery level, so a different SOC
    than forecast (more usage, less solar) resizes or moves the sale. Once
    the charge has run, a further top-up before the peak is only bought in
    quarters where the buy price is at least `spike_margin` below the peak
    price (it has to pay for itself), and the sale is sized on the level
    the battery is then expected to reach at the peak. Up to v0.5.11 the
    whole plan was fixed from the start of its charge until the sale ended.
    `replan` (a setting changed): not even a running window is kept.

    The margin is the real gain per kWh (as of 2026.10.44): what a kWh sold
    in the peak brings in minus what it cost to buy, charge and discharge -
    sell - buy / (charge efficiency x discharge efficiency) > margin. With
    prices including taxes the buy price is incl and the sell price bare
    (as from 2027), so the margin is what's really earned. Everywhere the
    margin is used (whether there's a spike, a later recharge, the top-up's
    price cap, the sale's price floor) it's that gain.

    The day's lowest buy price is the lowest one still ahead (as of
    2026.11.32), unless this spike's charge has already run.

    The sale is sized down to `spike_floor_kwh` (as of 2026.12.1, the Spike
    minimum SOC; None = the low threshold): what the battery really holds
    at the peak - the forecast with this plan's charge, never above its
    target - minus that floor and, when a cheaper recharge follows, minus
    the house's use until it. Nothing worth selling = no sale; up to
    2026.12.0 one quarter was always sold.

    `floor_by_hour` (as of 2026.12.22): the emergency reserve per forecast
    hour. The sale leaves in every hour from its start until buying back pays
    (or to the end of the forecast) what that hour asks for - so little of it
    with the sun about to take over, and all of it in the evening.

    The charge window never starts or ends in a quarter whose buy price is
    above the peak price x losses (as of 2026.12.6): those edges are left
    out and the battery is charged as far as the rest of the window gets
    it."""
    prev = prev or {"active": False}
    if not replan and prev.get("active") and (
        prev.get("charge_start_unit", -1) <= cur_unit < prev.get("charge_end_unit", -1)
        or prev.get("window_start_unit", -1) <= cur_unit < prev.get("window_end_unit", -1)
        or prev.get("discharge_start_unit", -1) <= cur_unit < prev.get("discharge_end_unit", -1)
    ):
        return prev
    losses = max(charge_efficiency * discharge_efficiency, 0.01)
    # The charge leg of this spike has already run (or had nothing to buy)
    # and its sale is still ahead or running: any further charge is a top-up.
    topup = bool(
        prev.get("active")
        and prev.get("charge_end_unit", -1) <= cur_unit < prev.get("discharge_end_unit", -1)
    )
    # A sale already under way (only re-planned on `replan`) keeps its peak
    # even though that quarter may be in the past by now.
    running_peak = (
        prev.get("high_price_unit")
        if prev.get("active") and prev.get("discharge_start_unit", -1) <= cur_unit < prev.get("discharge_end_unit", -1)
        else None
    )

    prices = all_price
    buy = buy_price if buy_price is not None else all_price
    forecast = battery_forecast
    neg = neg_plan or {"active": False}
    neg_excl_start = neg.get("charge_start_unit", -1) if neg.get("active") else -1
    neg_excl_end = neg.get("charge_end_unit", -1) if neg.get("active") else -1
    high_sentinel = 999
    masked_prices = [
        high_sentinel if (neg.get("active") and neg_excl_start <= i < neg_excl_end) else buy[i]
        for i in range(len(buy))
    ]

    found = False
    day_start_sel = 0
    low_abs = high_abs = 0
    day_min = day_max = 0.0
    # today and tomorrow, each a whole day: 92-100 units on a summer-time
    # change day (today_units = len(today), as of 2026.10.25)
    # The cheapest buy price only counts from the current quarter on (as of
    # 2026.11.32): a cheap quarter that's already past can't be bought any
    # more. Up to 2026.11.31 the whole day counted, so last night's low made
    # a spike "worth it" at 10:45 and the charge went in the cheapest window
    # still ahead - at a price above the peak (Timo, A, 11 Nov: 0.364 incl
    # at 03:45 vs 0.453 at 17:45 cleared a 0.045 margin, the charge would
    # have bought 11.5 kWh at 0.56 incl). Only once this spike's charge has
    # run (its sale still ahead or running) does the past low still count.
    charged = topup or running_peak is not None
    day_len_sel = 96
    for day_start, day_len in ((0, today_units), (today_units, len(prices) - today_units)):
        if found or day_len < 92 or (day_start + day_len) > len(prices):
            continue
        d_min = d_max = None
        min_idx = max_idx = day_start
        min_from = day_start if charged else max(day_start, cur_unit)
        for i in range(day_start, day_start + day_len):
            if neg.get("active") and neg_excl_start <= i < neg_excl_end:
                continue
            if i >= min_from and (d_min is None or buy[i] < d_min):
                d_min, min_idx = buy[i], i
            if d_max is None or prices[i] > d_max:
                d_max, max_idx = prices[i], i
        if d_min is not None and (d_max - d_min / losses) > spike_margin:
            if min_idx < max_idx and (max_idx > cur_unit or max_idx == running_peak):
                found = True
                day_start_sel = day_start
                day_len_sel = day_len
                low_abs, high_abs = min_idx, max_idx
                day_min, day_max = d_min, d_max

    if not found:
        return {"active": False}

    after = buy[high_abs + 1 :]
    later_min = min(after) if after else None
    recharge_qualifies = later_min is not None and (day_max - later_min / losses) > spike_margin
    recharge_unit = high_abs + 1 + after.index(later_min) if recharge_qualifies else high_abs

    hour_index_high = min(max((high_abs - cur_unit) // 4, 0), len(forecast) - 1) if forecast else 0
    solar_only_level = float(forecast[hour_index_high]) if forecast else 0.0
    if solar_only_level >= high_threshold_kwh:
        charge_target_level = high_threshold_kwh - 0.1
    else:
        charge_target_level = upper_limit_kwh
    charge_needed_kwh = max(charge_target_level - solar_only_level, 0)
    # minimum_charge_target_kwh is the smallest amount any charge buys. The
    # low charge plan rounds a smaller need UP to it; the spike plan can't
    # (its target is already the top of the battery, charge_target_level
    # above), so here a forecasted gap smaller than it is SKIPPED instead -
    # treated as "close enough to full," so no charge window is scheduled and nothing
    # shows up on the charge sensors for it (Timo's reported case: a 1.16
    # kWh top-up scheduled purely to counteract a small forecasted dip
    # before the day's price peak).
    if charge_needed_kwh < minimum_charge_target_kwh:
        charge_needed_kwh = 0.0

    charge_per_unit = charge_speed_kw / 4
    hour_index_low = min(max((low_abs - cur_unit) // 4, 0), len(usage) - 1) if usage else 0
    relevant_usage = usage[0 : hour_index_low + 1]
    avg_usage_kwh = sum(relevant_usage) / len(relevant_usage) if relevant_usage else 0
    avg_usage_per_unit = avg_usage_kwh / 4
    effective_charge_per_unit = max((charge_per_unit - avg_usage_per_unit) * charge_efficiency, 0.1)
    charge_units_needed = max(math.ceil(charge_needed_kwh / effective_charge_per_unit), 0)

    topup_price_cap = None
    if topup and charge_units_needed > 0:
        # A top-up only buys in quarters that still pay for themselves: a
        # buy price at least spike_margin below the peak price. The longest
        # run of such quarters (up to what's needed) before the peak, the
        # cheapest one of that length.
        topup_price_cap = (day_max - spike_margin) * losses
        ok = [masked_prices[i] <= topup_price_cap for i in range(len(masked_prices))]
        best = None
        for n in range(min(charge_units_needed, max(high_abs - cur_unit, 0)), 0, -1):
            for s in range(cur_unit, high_abs - n + 1):
                if all(ok[s : s + n]):
                    window_sum = sum(masked_prices[s : s + n])
                    if best is None or window_sum < best[1]:
                        best = (s, window_sum)
            if best is not None:
                charge_units_needed = n
                break
        if best is None:
            charge_units_needed = 0
            charge_needed_kwh = 0.0
        else:
            charge_needed_kwh = min(charge_needed_kwh, charge_units_needed * effective_charge_per_unit)
            if charge_needed_kwh < minimum_charge_target_kwh:
                charge_units_needed = 0
                charge_needed_kwh = 0.0

    if charge_units_needed == 0:
        charge_start = charge_end = cur_unit
    elif topup_price_cap is not None:
        charge_start = best[0]
        charge_end = charge_start + charge_units_needed
    else:
        search_end = high_abs
        window_len = search_end - cur_unit
        if window_len <= charge_units_needed:
            charge_start = cur_unit
        else:
            best_start = cur_unit
            best_sum = None
            for s in range(cur_unit, search_end - charge_units_needed + 1):
                window_sum = sum(masked_prices[s : s + charge_units_needed])
                if best_sum is None or window_sum < best_sum:
                    best_sum = window_sum
                    best_start = s
            charge_start = best_start
        charge_end = charge_start + charge_units_needed

    if charge_rates is not None and charge_needed_kwh > 0:
        # As of 2026.10.4: with what the grid really adds per quarter (the
        # max charge speed minus the sun already charging), so the window is
        # long enough and skips quarters the sun already fills.
        allowed = None
        if topup_price_cap is not None:
            allowed = lambda u: masked_prices[u] <= topup_price_cap  # noqa: E731
        window = _rate_window(
            charge_needed_kwh, charge_rates, masked_prices, prices, cur_unit, high_abs,
            charge_imports or charge_per_unit, charge_efficiency, allowed,
        )
        if window is None and allowed is not None:
            # a top-up: the paying run that delivers the most, if that's enough
            best_run = None
            for st in range(cur_unit, min(high_abs, len(charge_rates))):
                total, en = 0.0, st
                while en < min(high_abs, len(charge_rates)) and allowed(en) and total < charge_needed_kwh:
                    total += charge_rates[en]
                    en += 1
                if en > st and (best_run is None or total > best_run[2] + 1e-9):
                    best_run = (st, en, total)
            if best_run is not None and best_run[2] >= minimum_charge_target_kwh:
                window = (best_run[0], best_run[1])
                charge_needed_kwh = round(best_run[2], 3)
            else:
                charge_needed_kwh = 0.0
        elif window is None:
            window = _rate_window_from(charge_needed_kwh, charge_rates, cur_unit, max(high_abs - cur_unit, 1))
            charge_needed_kwh = min(charge_needed_kwh, sum(charge_rates[window[0]:window[1]]))
        if charge_needed_kwh > 0 and window is not None:
            charge_start, charge_end = window
            charge_units_needed = charge_end - charge_start
            effective_charge_per_unit = charge_needed_kwh / charge_units_needed
        else:
            charge_start = charge_end = cur_unit
            charge_units_needed = 0

    # The charge window's dear edges left out (as of 2026.12.6): a window
    # that needs more than the cheap stretch gives (the night limit's slow
    # quarters) grew into the evening peak's flank and the morning's rise.
    # From both ends, a quarter whose buy price is above what its kWh brings
    # in at the peak (peak price x losses) is dropped; the quarters in
    # between stay, even the ones just above the top-up's cap. The battery
    # then reaches less than full and the sale is sized on that level; what
    # the house still needs the low charge plan covers. The top-up has its
    # own, stricter cap and isn't trimmed here.
    if not topup and charge_needed_kwh > 0 and charge_end > charge_start:
        edge_cap = day_max * losses
        edge_start, edge_end = charge_start, charge_end
        while edge_start < edge_end and masked_prices[edge_start] > edge_cap:
            edge_start += 1
        while edge_end > edge_start and masked_prices[edge_end - 1] > edge_cap:
            edge_end -= 1
        if (edge_start, edge_end) != (charge_start, charge_end):
            if edge_end <= edge_start:
                charge_start = charge_end = cur_unit
                charge_units_needed = 0
                charge_needed_kwh = 0.0
            else:
                if charge_rates is not None:
                    reach = sum(float(charge_rates[u]) if u < len(charge_rates) else effective_charge_per_unit
                                for u in range(edge_start, edge_end))
                else:
                    reach = (edge_end - edge_start) * effective_charge_per_unit
                charge_needed_kwh = min(charge_needed_kwh, reach)
                charge_start, charge_end = edge_start, edge_end
                charge_units_needed = edge_end - edge_start
                effective_charge_per_unit = charge_needed_kwh / charge_units_needed

    # The charge only for what fits in the battery (as of 2026.12.2): the
    # window above is as long as the whole need to the peak - the house's
    # use included - but once the battery is full the rest of it is the
    # house from the grid. The battery is filled in the cheapest run of the
    # window that brings it from where it is at the window's start to the
    # target; the window's other quarters are the house from the grid (the
    # battery stays as it is before the charge, full after it).
    window_start, window_end = charge_start, charge_end
    grid_units: list[int] = []
    if not topup and charge_end - charge_start > 1 and forecast and charge_needed_kwh > 0:
        # Only where the grid is as cheap as it pays to buy for the peak: the
        # top-up's cap, (peak - margin) x losses. A window running into
        # dearer quarters doesn't take the house from the grid there.
        paying = (day_max - spike_margin) * losses
        h0 = cur_unit - cur_unit % 4
        top = charge_target_level
        per = effective_charge_per_unit
        # what each quarter really adds (as of 2026.12.5): the window's
        # average overstates a block in the night limit when the window
        # starts before it, so the block came out too short
        unit_rate = (lambda u: charge_rates[u]) if charge_rates is not None else (lambda u: per)
        best_block = None
        span = charge_end - charge_start
        for n in range(max(int(min_block_units), 1), span):
            cands = []
            for s0 in range(charge_start, charge_end - n + 1):
                cands.append((sum(masked_prices[s0:s0 + n]), s0))
            for _cost, s0 in sorted(cands):
                hold = [u for u in range(charge_start, charge_end)
                        if not s0 <= u < s0 + n and masked_prices[u] <= paying]
                lv = spike_levels(forecast, h0, s0, s0 + n, per, top, grid_units=hold,
                                  rates=[unit_rate(u) for u in range(s0, s0 + n)])
                end_idx = min(max((s0 + n - 1 - h0) // 4, 0), len(lv) - 1)
                if lv[end_idx] >= top - 0.05:
                    best_block = (s0, s0 + n, hold)
                break  # only the cheapest window of this length
            if best_block is not None:
                break
        if best_block is not None:
            charge_start, charge_end, grid_units = best_block
    hold_unit_kwh = round(avg_usage_per_unit, 3)
    block_rates = (
        [round(float(charge_rates[u]), 4) if u < len(charge_rates) else round(effective_charge_per_unit, 4)
         for u in range(charge_start, charge_end)]
        if charge_rates is not None and charge_needed_kwh > 0 else None
    )

    discharge_per_unit = spike_discharge_speed_kw / 4
    relevant_usage_d = usage[0 : hour_index_high + 1]
    avg_usage_kwh_d = sum(relevant_usage_d) / len(relevant_usage_d) if relevant_usage_d else 0
    avg_usage_per_unit_d = avg_usage_kwh_d / 4
    effective_discharge_per_unit = min(discharge_per_unit + avg_usage_per_unit_d, _max_per_unit(max_discharge_kw)) / discharge_efficiency

    floor_kwh = low_threshold_kwh if spike_floor_kwh is None else spike_floor_kwh
    forecast_min = min(forecast) if forecast else floor_kwh
    max_safe_surplus = max(forecast_min - floor_kwh, 0)
    if floor_by_hour and forecast:
        max_safe_surplus = max(min(v - _floor_at(floor_kwh, floor_by_hour, h) for h, v in enumerate(forecast)), 0)
    # What the battery is expected to hold at the peak (as of 2026.12.1):
    # the forecast with this plan's charge, which stops at the target - the
    # house uses the battery between the charge and the peak. Once the
    # charge has run, the live forecast plus any top-up still bought.
    if forecast:
        levels = spike_levels(
            forecast, cur_unit - cur_unit % 4, charge_start, charge_end,
            effective_charge_per_unit if charge_needed_kwh > 0 else 0.0, charge_target_level,
            grid_units=grid_units, rates=block_rates,
        )
        level_at_peak = min(levels[hour_index_high], charge_target_level)
    else:
        levels = []
        level_at_peak = charge_target_level
    aggressive_target_kwh = max(level_at_peak - floor_kwh, 0)
    recharge_from_unit = None
    if recharge_qualifies:
        # the house's use from the peak until buying back pays (as of
        # 2026.12.1): to the end of the first run of quarters after the peak
        # whose buy price clears the margin, as long as the shortest charge
        # block - from there a charge is cheaper than what the sale brought
        # in, so the low charge plan can buy it back there and not before
        # the peak. The deepest the forecast goes below its level at the
        # peak in between.
        def pays(u: int) -> bool:
            return day_max - buy[u] / losses > spike_margin
        n = max(int(min_block_units), 1)
        recharge_from_unit = next(
            (u + n for u in range(high_abs + 1, len(buy) - n + 1) if all(pays(x) for x in range(u, u + n))),
            recharge_unit,
        )
        hour_index_recharge = min(max((recharge_from_unit - cur_unit) // 4, hour_index_high), len(forecast) - 1) if forecast else 0
        lowest = min(float(x) for x in forecast[hour_index_high:hour_index_recharge + 1]) if forecast else 0.0
        natural_decline_to_recharge = max(solar_only_level - lowest, 0)
        # with the automatic safety buffer on (as of 2026.12.8) it isn't in
        # the floor but a margin on this use - how far the forecast may be off
        natural_decline_to_recharge *= 1.0 + max(usage_margin_frac, 0.0)
        raw_desired_discharge_kwh = max(aggressive_target_kwh - natural_decline_to_recharge, 0)
        desired_discharge_kwh = raw_desired_discharge_kwh
    else:
        raw_desired_discharge_kwh = aggressive_target_kwh
        desired_discharge_kwh = min(raw_desired_discharge_kwh, max_safe_surplus)
    # what the emergency reserve leaves to sell, per forecast hour (as of
    # 2026.12.22): the level there minus what that hour asks for. Up to then
    # the highest hour of the day counted for every sale, so before a sunny
    # day it kept a whole night's reserve.
    reserve_room: dict[int, float] = {}
    if floor_by_hour and forecast:
        for h in range(min(hour_index_recharge if recharge_qualifies else len(forecast) - 1, len(floor_by_hour) - 1) + 1):
            # before the peak the minimum itself too: a sale that's done before
            # it can't count on the sun until the peak
            level, keep = levels[h], _floor_at(floor_kwh, floor_by_hour, h)
            if h >= hour_index_high:
                keep = floor_by_hour[h]
                change = float(forecast[h]) - solar_only_level
                if change < 0:
                    change *= 1.0 + max(usage_margin_frac, 0.0)
                level = min(level_at_peak + change, max(charge_target_level, level_at_peak))
            reserve_room[h] = max(level - keep, 0.0)
        desired_discharge_kwh = min([desired_discharge_kwh] + [v for h, v in reserve_room.items() if h >= hour_index_high])
    capped_by_energy_limit = desired_discharge_kwh < raw_desired_discharge_kwh

    def reserve_kept(first: int, units: int) -> bool:
        """A sale in these quarters leaves every hour its reserve."""
        h0 = cur_unit - cur_unit % 4
        return all(
            min(min(max(h0 + (h + 1) * 4 - first, 0), units) * effective_discharge_per_unit, desired_discharge_kwh) <= room + 1e-6
            for h, room in reserve_room.items() if h0 + (h + 1) * 4 > first)

    desired_units = max(math.ceil(desired_discharge_kwh / effective_discharge_per_unit), 1)

    # The sale window (as of 2026.12.8): one block of at least the minimum
    # charge/sale duration, its average sell price above the floor (the
    # margin included) and every quarter in it still earning something
    # (strictly above the floor without the margin) - the highest-earning such block, as
    # long as the sale needs or shorter when no longer one fits. Up to then
    # only the unbroken run of quarters above the floor around the peak, so
    # a dearer quarter just past a slightly cheaper one was never sold.
    discharge_price_floor = (int(day_min * 100) / 100) / losses + spike_margin
    sale_pays_floor = (int(day_min * 100) / 100) / losses
    day_end = day_start_sel + day_len_sel
    min_units = max(int(min_block_units), 1)
    lo = max(cur_unit, low_abs + 1, day_start_sel, charge_end if charge_needed_kwh > 0 else 0)
    hi = min(day_end, len(prices))
    discharge_units_needed = 0
    discharge_start = high_abs
    cut_by_reserve = False
    for length in range(desired_units, min_units - 1, -1):
        best_start = None
        best_sum = None
        for s0 in range(lo, hi - length + 1):
            window = prices[s0:s0 + length]
            if any(p is None or p <= sale_pays_floor + 1e-9 for p in window):
                continue
            total = sum(window)
            if total / length < discharge_price_floor:
                continue
            if best_sum is None or total > best_sum:
                if not reserve_kept(s0, length):
                    cut_by_reserve = True
                    continue
                best_sum, best_start = total, s0
        if best_start is not None:
            discharge_units_needed, discharge_start = length, best_start
            break
    # sold less than it could because of the prices (no block, or a shorter one)
    discharge_capped_by_price = not cut_by_reserve and (
        0 < discharge_units_needed < desired_units
        or (discharge_units_needed == 0 and desired_discharge_kwh >= MIN_SPIKE_SALE_KWH and desired_units >= min_units)
    )
    discharge_end = discharge_start + discharge_units_needed
    # Never more than worked out above (as of 2026.12.1): the last quarter
    # stops early. Nothing to sell = no sale window at all.
    discharge_target_kwh = round(min(discharge_units_needed * effective_discharge_per_unit, desired_discharge_kwh), 2)
    # why there's no sale (as of 2026.12.4, for the cards and the status;
    # as of 2026.12.8 also too small for one block of the minimum duration,
    # or no such block above the floor)
    if desired_discharge_kwh >= MIN_SPIKE_SALE_KWH and discharge_units_needed > 0:
        sale_reason = "planned"
    elif desired_discharge_kwh > 0 and (desired_discharge_kwh < MIN_SPIKE_SALE_KWH or desired_units < min_units):
        sale_reason = "too_small"
    else:
        sale_reason = "below_floor"
    if sale_reason != "planned":
        discharge_start = discharge_end = high_abs
        discharge_target_kwh = 0.0
    # what this plan's charge really puts in the battery: up to the target
    # from the level at its start (the rest of the window feeds the house)
    if charge_needed_kwh > 0 and forecast:
        start_idx = min(max((window_start - cur_unit) // 4, 0), len(forecast) - 1)
        charge_battery_kwh = min(charge_needed_kwh, max(charge_target_level - float(forecast[start_idx]), 0))
    else:
        charge_battery_kwh = charge_needed_kwh

    return {
        "active": True,
        "day_start": day_start_sel,
        "low_price_unit": low_abs,
        "high_price_unit": high_abs,
        "day_min_price": day_min,
        "day_max_price": day_max,
        "recharge_qualifies": recharge_qualifies,
        "recharge_unit": recharge_unit,
        "recharge_from_unit": recharge_from_unit,
        "charge_target_level_kwh": round(charge_target_level, 2),
        "charge_needed_kwh": round(charge_needed_kwh, 2),
        "charge_battery_kwh": round(charge_battery_kwh, 2),
        "window_start_unit": window_start,
        "window_end_unit": window_end,
        "grid_units": grid_units,
        "grid_unit_kwh": [hold_unit_kwh] * len(grid_units),
        "topup": topup,
        "topup_price_cap": round(topup_price_cap, 4) if topup_price_cap is not None else None,
        "level_at_peak_kwh": round(level_at_peak, 2),
        "charge_start_unit": charge_start,
        "charge_end_unit": charge_end,
        "discharge_target_kwh": discharge_target_kwh,
        "discharge_desired_kwh": round(desired_discharge_kwh, 2),
        # with the emergency reserve at the peak, where that's higher
        "floor_kwh": round(_floor_at(floor_kwh, floor_by_hour, hour_index_high), 2),
        "sale_reason": sale_reason,
        "capped_by_energy_limit": capped_by_energy_limit,
        "discharge_price_floor": round(discharge_price_floor, 3),
        "discharge_capped_by_price": discharge_capped_by_price,
        "discharge_start_unit": discharge_start,
        "discharge_end_unit": discharge_end,
        "effective_charge_per_unit": round(effective_charge_per_unit, 4),
        "grid_rates": block_rates,
        "effective_discharge_per_unit": round(effective_discharge_per_unit, 4),
    }


# (as of 2026.12.2) a charge that ends with the battery at least this full
# and is followed straight by the house from the grid holds it full there
BALANCE_HOLD_SOC = 99.5

# The smallest spike sale worth making (as of 2026.12.1): less is left
# alone, a few hundred Wh isn't worth a sale window.
MIN_SPIKE_SALE_KWH = 1.0


def spike_sale_bought_back_dear(
    spike: Optional[dict], low: Optional[dict], buy: list[float], cur_unit: int, losses: float, margin: float
) -> bool:
    """Whether the low charge plan buys - a charge block or the house from
    the grid - in a quarter before the end of the spike sale at a price
    where selling doesn't pay (as of 2026.12.1): above (peak price -
    margin) x losses, the top-up's price cap. The sale is then dropped:
    what it sells would have to be bought back dearer first. A sale already
    running is never dropped."""
    spike = spike or {}
    low = low or {}
    if not spike.get("active") or not (spike.get("discharge_target_kwh") or 0) > 0:
        return False
    if spike.get("discharge_start_unit", 0) < cur_unit:
        return False
    end = spike.get("discharge_end_unit", 0)
    cap = (spike.get("day_max_price", 0.0) - margin) * max(losses, 0.01)
    units: set[int] = set()
    if low.get("active"):
        for b in low.get("blocks") or [{"start_unit": low.get("start_unit", 0), "end_unit": low.get("end_unit", 0)}]:
            units.update(range(b.get("start_unit", 0), b.get("end_unit", 0)))
        units.update(low.get("grid_units") or [])
    return any(cur_unit <= u < end and u < len(buy) and buy[u] > cap for u in units)


def without_spike_sale(spike: dict) -> dict:
    """The spike plan with its sale taken out (its charge stays)."""
    out = dict(spike)
    out["discharge_start_unit"] = out["discharge_end_unit"] = out.get("high_price_unit", 0)
    out["discharge_target_kwh"] = 0.0
    out["sale_dropped"] = "bought_back_dear"
    out["sale_reason"] = "bought_back_dear"
    return out


def with_spike_grid(low: Optional[dict], spike: Optional[dict]) -> dict:
    """The low charge plan with the spike plan's house-from-the-grid quarters
    added to its own (as of 2026.12.2) - for the cards and charts only."""
    low = dict(low or {})
    spike = spike or {}
    units = list(spike.get("grid_units") or []) if spike.get("active") else []
    if not units and not (spike.get("active") and spike.get("charge_end_unit", 0) > spike.get("charge_start_unit", 0)):
        return low
    blk = range(spike.get("charge_start_unit", 0), spike.get("charge_end_unit", 0))
    kwh = {u: k for u, k in zip(low.get("grid_units") or [], low.get("grid_unit_kwh") or []) if u not in blk}
    for u, k in zip(units, spike.get("grid_unit_kwh") or [0.0] * len(units)):
        kwh.setdefault(u, k)
    order = sorted(kwh)
    low["grid_units"] = order
    low["grid_unit_kwh"] = [kwh[u] for u in order]
    return low


def compose_forecast_with_spike(
    raw: list[float], spike: dict, cur_unit: int, now: datetime, cap: float
) -> list[float]:
    if not spike.get("active"):
        return list(raw)

    per_unit = spike["effective_charge_per_unit"] if spike.get("charge_needed_kwh", 0) > 0 else 0.0
    sale_unit = spike["discharge_start_unit"]
    sale_kwh = spike.get("discharge_target_kwh", 0) or 0.0
    # a running sale (as of 2026.12.7): the forecast starts from the battery
    # as measured, with what's been sold already out of it - only what the
    # rest of the sale window still takes comes off, from now. Up to then
    # the whole sale came off again and the low charge plan saw the battery
    # far below its floor for as long as the sale ran.
    if sale_kwh > 0 and sale_unit <= cur_unit < spike.get("discharge_end_unit", sale_unit):
        done_in_quarter = ((now.minute % 15) * 60 + now.second) / 900.0
        quarters_left = max(spike["discharge_end_unit"] - cur_unit - done_in_quarter, 0.0)
        per_sale_unit = spike.get("effective_discharge_per_unit")
        if per_sale_unit:
            sale_kwh = min(sale_kwh, quarters_left * float(per_sale_unit))
        sale_unit = cur_unit
    levels = spike_levels(
        raw, _hour0_start_unit(cur_unit, now), spike["charge_start_unit"], spike["charge_end_unit"], per_unit,
        min(cap, spike.get("charge_target_level_kwh", cap)), sale_unit,
        sale_kwh, grid_units=spike.get("grid_units") or (),
        rates=spike.get("grid_rates") if per_unit > 0 else None,
    )
    # capped up to the sale, as the charge side always was; after it as it is
    hour0 = _hour0_start_unit(cur_unit, now)
    sale_hour = max((spike["discharge_start_unit"] - hour0) // 4, 0)
    return [round(min(v, cap) if h < sale_hour else v, 2) for h, v in enumerate(levels)]


def spike_levels(
    raw: list[float], hour0_start_unit: int, charge_start: int, charge_end: int, per_unit: float,
    top: float, sale_unit: Optional[int] = None, sale_kwh: float = 0.0, grid_units=(),
    rates: Optional[list[float]] = None,
) -> list[float]:
    """The battery per hour with a spike plan (as of 2026.12.1): the raw
    forecast plus the charge bought so far, the charge never taking the
    battery over `top` (the target: past it the grid feeds the house, it
    isn't stored), minus the sale from the hour it starts in - so the
    battery runs down with the house's use between the charge and the peak
    and the sale comes off what's really left. Up to 2026.12.0 each hour
    was the raw forecast plus all the charge so far, capped, which kept the
    battery full until the peak, and after it the target minus the sale.

    `rates` (as of 2026.12.5): what each quarter of the charge really adds
    (from charge_start on, forecasting.grid_charge_rates - the night limit
    in it); without them every quarter adds `per_unit`."""
    values: list[float] = []
    delta = 0.0
    sold = False
    held = set(grid_units or ())
    for h in range(len(raw)):
        hour_start_unit = hour0_start_unit + (h * 4)
        hour_end_unit = hour_start_unit + 4
        # the house from the grid (as of 2026.12.2): the battery doesn't go
        # down in those quarters - what the house uses is added back
        hold_q = sum(1 for u in range(hour_start_unit, hour_end_unit) if u in held)
        if hold_q and h > 0:
            delta += max(raw[h - 1] - raw[h], 0.0) * hold_q / 4
            if raw[h] + delta > top:
                delta = max(top - raw[h], 0.0)
        overlap = max(min(hour_end_unit, charge_end) - max(hour_start_unit, charge_start), 0)
        if overlap and per_unit > 0:
            if rates:
                first = max(hour_start_unit, charge_start)
                delta += sum(
                    float(rates[u - charge_start]) if 0 <= u - charge_start < len(rates) else per_unit
                    for u in range(first, first + overlap)
                )
            else:
                delta += overlap * per_unit
            if raw[h] + delta > top:
                delta = max(top - raw[h], 0.0)
        if not sold and sale_kwh > 0 and sale_unit is not None and hour_end_unit > sale_unit:
            sold = True
            delta -= sale_kwh
        values.append(raw[h] + delta)
    return values


# ---------------------------------------------------------------------------
# Low charge plan / High discharge plan
# ---------------------------------------------------------------------------
def compute_low_charge_plan(
    prev: Optional[dict],
    cur_unit: int,
    forecast_with_spike: list[float],
    now: datetime,
    charge_speed_kw: float,
    low_threshold_kwh: float,
    minimum_charge_target_kwh: float,
    upper_limit_kwh: float,
    usage: list[float],
    all_price: list[float],
    planning_horizon_hours: int,
    battery_now_kwh: float,
    high_threshold_kwh: Optional[float] = None,
    buy_price: Optional[list[float]] = None,
    charge_efficiency: float = 1.0,
    discharge_efficiency: float = 1.0,
    replan: bool = False,
    floor_kwh: Optional[float] = None,
    peak_kwh: Optional[float] = None,
    charge_rates: Optional[list[float]] = None,
    charge_buffer_kwh: float = 0.0,
    min_charge_units: int = 2,
    hold_rates: Optional[list[float]] = None,
    hold_factor: float = 1.0,
    charge_imports: Optional[list[float]] = None,
    deficit: bool = False,
    sun_extra: Optional[list[float]] = None,
    price_ref: Optional[float] = None,
    later_max: "Optional[float | Callable[[int, int], Optional[float]]]" = None,
    blocked_units: Optional[set[int]] = None,
    spare_units: Optional[dict[int, float]] = None,
    floor_by_hour: Optional[list[float]] = None,
) -> dict:
    """The charge window is picked by `buy_price` (price + transport, as of
    v0.4.0; defaults to all_price).

    `hold_rates` / `hold_factor` (as of 2026.10.41): the house from the grid
    at low prices instead of from the battery - see _schedule_charge; the
    quarters chosen are in `grid_units` (also when nothing is charged).

    `charge_efficiency` / `discharge_efficiency` (0-1, as of v0.4.3): what
    reaches the battery per kWh charged, and what the battery has to
    deliver per kWh taken out (/ efficiency) - every per-unit rate is on
    the battery side, like the forecast it's compared with.

    `minimum_charge_target_kwh` is the smallest amount any charge buys
    (as of v0.2.17; before that it was a battery LEVEL the dip was lifted
    to). The dip is lifted back to the low threshold; if that needs less
    than the minimum, the charge is rounded up to it - but never so far that
    the later forecast peak would cross `high_threshold_kwh`, which would
    only make the discharge plan sell the extra again.

    `replan` (as of v0.5.12): a setting changed since the last cycle, so a
    window that's already running is not kept but planned afresh from now.

    `floor_kwh` (as of v0.5.13): in solar deficit mode the coordinator passes
    the solar SURPLUS minimum here, below the deficit minimum that is
    `low_threshold_kwh`. The surplus minimum stays the hard floor - a dip
    below it is charged for before the battery gets there, uncapped, as
    always. The band between the two is not urgent (deficit mode looks 120
    hours ahead): a dip that only reaches into that band is charged in the
    cheapest window before its lowest point (as of 2026.10.8; before the
    dip was over until then) or before the battery would reach the floor, and only as much as still fits under 100% at the
    forecast peak - nothing bought now is lost again to a solar day that
    fills the battery later. Less than the minimum charge target fitting
    means no charge for it now (the deficit minimum is picked up again
    after that peak). None (surplus mode) = one threshold, as before.

    `peak_kwh` (as of 2026.10.1): the coordinator passes the forecast clipped
    at 100% (what the battery will really hold - after a day that fills it,
    the energy over the top is gone, so a dip the next morning is deeper
    than the running sum says) and here the highest UNCLIPPED level within
    the horizon, which is what "how much still fits under 100% / under max
    SOC at the peak" is measured against. None = the forecast's own maximum.

    `charge_rates` (as of 2026.10.4): per quarter what a grid charge really
    adds (forecasting.grid_charge_rates - the battery's max charge speed
    minus the solar already charging it). With it the window is long enough
    to really deliver the amount and avoids quarters the sun already fills,
    and it stops on the forecast level at its end plus the amount; without
    it, the configured charge speed is assumed for every quarter.

    `charge_buffer_kwh` (as of 2026.10.4, the Safety buffer): a charge lifts
    the dip to the low threshold PLUS this, so a bit more usage or less sun
    than forecast doesn't take the battery just under it. When to charge
    still follows the threshold itself.

    With `charge_rates` (as of 2026.10.6) the charge isn't one window but
    the cheapest quarters before each part of it is needed - a dip that
    deepens over two days is bought partly tonight and partly in a cheaper
    valley later, when that's still in time - in blocks of at least
    `min_charge_units` quarters (the Minimum charge duration). The plan's
    window is the first block; `blocks` lists them all, and the rest is
    planned again once the first is done.

    Follow-up (as of 2026.10.13): once the first block of a charge in
    several blocks has started, the plan carries `follow_up_until` (epoch:
    the end of its last block). Until then a dip counts from the low
    threshold PLUS the Safety buffer, not the threshold itself - the first
    block often already lifts the forecast above the threshold, and without
    this the rest of the charge (the buffer) was dropped, so a bit more
    usage or less sun than forecast brought the breach back. What the
    follow-up buys isn't rounded up to the minimum charge target (the
    original charge already was); less than FOLLOW_UP_MIN_KWH is left out.
    """
    prev = prev or {"active": False}
    if not replan and prev.get("active") and prev.get("start_unit", -1) <= cur_unit < prev.get("end_unit", -1):
        # Live-target early stop (Timo's proposal): the window's own length
        # (units_needed, below) is always rounded UP to a whole 15-minute
        # unit at the full configured charge rate, so a small target_kwh
        # can finish well before the unit's 15 minutes are up - continuing
        # to command the full rate for the rest of the window overshoots
        # past what was actually needed. target_energy_kwh (set once below,
        # the moment this window was found - which, since this function
        # keeps re-searching fresh every cycle right up until start_unit
        # actually arrives, is always genuinely "now") gives
        # compute_system_status a second stop condition alongside the
        # existing end_unit timeout: whichever comes first. Once reached,
        # target_reached latches permanently for the rest of this window
        # (checked here, not recomputed live in compute_system_status)
        # specifically so a brief post-stop dip in the setpoint readback
        # can never flip it back to "Actief"/"Start charge" and restart
        # the session - see the same reasoning in compute_high_discharge_plan.
        updated = prev
        if len(prev.get("blocks") or []) > 1:
            until = _unit_epoch(now, cur_unit, prev["blocks"][-1]["end_unit"])
            if (prev.get("follow_up_until") or 0) < until:
                updated = {**prev, "follow_up_until": until}
        if not updated.get("target_reached") and battery_now_kwh >= updated.get("target_energy_kwh", float("inf")):
            updated = {**updated, "target_reached": True}
        return updated

    forecast = forecast_with_spike[0 : planning_horizon_hours + 1]
    charge_per_unit = charge_speed_kw / 4
    # the rest of a charge in several blocks whose first block ran (as of
    # 2026.10.13): dips count from the threshold + Safety buffer until then
    follow_until = prev.get("follow_up_until")
    follow_up = follow_until is not None and now.timestamp() < follow_until
    detect_kwh = low_threshold_kwh + max(charge_buffer_kwh, 0.0) if follow_up else low_threshold_kwh

    def _carry(plan: dict) -> dict:
        if follow_up and (plan.get("follow_up_until") or 0) < follow_until:
            plan = {**plan, "follow_up_until": follow_until}
        return plan

    if floor_kwh is not None and floor_kwh < low_threshold_kwh:
        soft = _soft_low_charge(
            forecast, cur_unit, now, charge_speed_kw, low_threshold_kwh, floor_kwh, minimum_charge_target_kwh,
            upper_limit_kwh, usage, all_price, battery_now_kwh, high_threshold_kwh, buy_price, charge_efficiency,
            discharge_efficiency, peak_kwh, charge_rates, charge_buffer_kwh, min_charge_units, follow_up,
            hold_rates, hold_factor, charge_imports, deficit, sun_extra, price_ref, later_max, blocked_units, spare_units,
            floor_by_hour,
        )
        if soft is not None:
            return _carry(soft)

    hour_index = None
    for h in range(len(forecast)):
        if forecast[h] < detect_kwh:
            hour_index = h
            break

    if hour_index is None:
        return _carry({"active": False, "breach_unit": 999999})

    # Size the charge against the LOWEST point of this dip, not the first
    # hour it crosses below the threshold. The forecast usually keeps falling
    # for hours after that first crossing (evening/night usage with no
    # solar), so topping up only to cover the first-crossing hour leaves the
    # battery short again a few hours later. Live report: first crossing
    # 2.89 kWh (-> a 0.11 kWh "charge"), but the same dip kept falling to
    # -0.38 kWh five hours later, before solar recovered it - the real
    # shortfall was 3.38 kWh. The dip ends where the forecast climbs back
    # to the threshold (or at the end of the horizon); a later, separate dip
    # gets its own plan once this one is behind us. breach_unit (the
    # deadline) still comes from the FIRST crossing - the charge has to be
    # in before the battery first runs short. (The original template sensor
    # had this same first-crossing-only sizing; it was ported as-is.)
    dip_end = len(forecast)
    for h in range(hour_index + 1, len(forecast)):
        if forecast[h] >= detect_kwh:
            dip_end = h
            break
    value = min(forecast[hour_index:dip_end])

    units_to_next_hour = 4 - (now.minute // 15)
    breach_offset_units = units_to_next_hour + (hour_index * 4)
    breach_unit = cur_unit + breach_offset_units
    deficit = round(low_threshold_kwh + max(charge_buffer_kwh, 0.0) - value, 3)
    future_peak = peak_kwh if peak_kwh is not None else (max(forecast) if forecast else upper_limit_kwh)
    # Just what's missing to keep the dip at the low threshold + Safety
    # buffer (as of 2026.10.7; until then a charge also filled up to 100% at
    # the coming peak - in a slow system that meant hours of charging for
    # energy that wasn't needed). Rounded up to the minimum charge target.
    target_kwh = deficit
    rounded_up_to_minimum = False
    if follow_up and target_kwh < FOLLOW_UP_MIN_KWH:
        return _carry({"active": False, "breach_unit": 999999})
    if target_kwh < minimum_charge_target_kwh and not follow_up:
        room = (high_threshold_kwh - future_peak) if high_threshold_kwh is not None else minimum_charge_target_kwh
        rounded = max(target_kwh, min(minimum_charge_target_kwh, room))
        rounded_up_to_minimum = rounded > target_kwh
        target_kwh = rounded
    target_kwh = round(target_kwh, 3)

    relevant_usage = usage[0 : hour_index + 1]
    avg_usage_kwh = sum(relevant_usage) / len(relevant_usage) if relevant_usage else 0
    avg_usage_per_unit = avg_usage_kwh / 4
    effective_charge_per_unit = max((charge_per_unit - avg_usage_per_unit) * charge_efficiency, 0.1)
    units_needed = max(math.ceil(target_kwh / effective_charge_per_unit), 1)

    buy = buy_price if buy_price is not None else all_price
    search_end = min(breach_unit, len(buy))
    best_start = _best_price_window(buy, cur_unit, search_end, units_needed, cheapest=True)
    placed = None
    if charge_rates is not None:
        # each part of the dip bought before it's needed (hard); what it
        # fills up beyond that (headroom, the minimum) before the dip is
        # over, where it fits (as of 2026.10.6)
        hour0_unit = cur_unit - (now.minute // 15)
        level = low_threshold_kwh + max(charge_buffer_kwh, 0.0)
        requirements = []
        envelope = 0.0
        for h in range(hour_index, dip_end):
            envelope = max(envelope, level - forecast[h])
            if envelope > 0:
                requirements.append((hour0_unit + 4 * (h + 1), round(envelope, 4), True))
        if target_kwh > envelope + 1e-6:
            requirements.append((hour0_unit + 4 * dip_end, target_kwh, False))
        # the lowest point of the whole horizon (as of 2026.10.19): every
        # later dip as a soft part, each before its own hours - what fits
        # under 100% goes in now, in the cheapest quarters
        total_kwh, later = _later_dips(forecast, dip_end, level, None, max(target_kwh, envelope), 0.0, hour0_unit)
        requirements += later

        holds: list[int] = []

        def schedule(reqs: list[tuple[int, float, bool]]) -> list[int]:
            holds.clear()
            return _schedule_charge(
                reqs, charge_rates, buy, all_price, cur_unit, len(buy), charge_imports or charge_speed_kw / 4,
                charge_efficiency, max(min_charge_units, 1), forecast, hour0_unit, upper_limit_kwh,
                hold_rates=hold_rates, hold_factor=hold_factor, holds_out=holds, deficit=deficit,
                price_ref=price_ref, later_max=later_max, blocked_units=blocked_units, spare_units=spare_units,
            )

        if follow_up:
            # the rest of a charge in blocks (follow-up, as of 2026.10.34):
            # only what keeps the dip at the threshold itself is due before
            # each hour; the Safety buffer on top comes with the next charge,
            # in its cheaper quarters, by the end of the known prices - and
            # only where it fits under 100%: when it doesn't (the sun fills the
            # battery after it anyway), it isn't bought at all
            relaxed: list[tuple[int, float, bool]] = []
            env = 0.0
            for h in range(hour_index, dip_end):
                env = max(env, low_threshold_kwh - forecast[h])
                if env > 0:
                    relaxed.append((hour0_unit + 4 * (h + 1), round(env, 4), True))
            relaxed.append((hour0_unit + 4 * len(forecast), max(target_kwh, envelope), False))
            units = schedule(relaxed + later)
        else:
            units = schedule(requirements)
        grid = _grid_use_fields(holds, hold_rates)
        hold_map = dict(zip(grid.get("grid_units", []), grid.get("grid_unit_kwh", [])))
        blocks = _charge_blocks(units, charge_rates, max(total_kwh - grid.get("grid_kwh", 0.0), 0.0), forecast,
                                battery_now_kwh, cur_unit, hour0_unit, upper_limit_kwh, holds=hold_map,
                                floor_kwh=low_threshold_kwh + max(charge_buffer_kwh, 0.0),
                                sun_extra=sun_extra)
        if not blocks:
            # everything needed after the known prices: planned when they come
            # (or met by taking the house from the grid, as of 2026.10.41)
            return _carry({"active": False, "breach_unit": breach_unit, "deferred_kwh": round(target_kwh, 3), **grid})
        placed = _blocks_plan(blocks, target_kwh)
        placed.update(grid)
        placed["lowest_kwh"] = round(min(forecast[hour_index:]), 3)
        placed["horizon_target_kwh"] = total_kwh

    plan = {
        "active": True,
        "deficit_kwh": deficit,
        "dip_min_kwh": round(value, 3),
        "target_kwh": target_kwh,
        "rounded_up_to_minimum": rounded_up_to_minimum,
        "avg_home_load_kw": round(avg_usage_kwh, 3),
        "effective_charge_per_unit": round(effective_charge_per_unit, 4),
        # what the grid charge adds per 15 minutes, on top of solar/usage -
        # for drawing it in the forecast (as of 2026.10.3)
        "grid_rate_per_unit": round(charge_per_unit * charge_efficiency, 4),
        "discharge_efficiency": discharge_efficiency,
        "units_needed": units_needed,
        "breach_unit": breach_unit,
        "start_unit": best_start,
        "end_unit": best_start + units_needed,
        # See the live-target early-stop comment above: computed here,
        # every single fresh (non-echoed) cycle, using whatever
        # battery_now_kwh genuinely is *right now* - and since this
        # function keeps recomputing fresh every cycle until cur_unit
        # actually reaches start_unit (only then does the echo branch
        # above start firing), the LAST fresh computation before that
        # happens always has start_unit == cur_unit, so battery_now_kwh
        # here is already accurate for "right as the window begins," with
        # no separate re-anchoring step needed.
        "target_energy_kwh": round(battery_now_kwh + target_kwh, 3),
        "target_reached": False,
    }
    if placed:
        plan.update(placed)
    if follow_up:
        plan["follow_up"] = True
    return _carry(plan)


def _unit_epoch(now: datetime, cur_unit: int, unit: int) -> int:
    """Epoch of the start of 15-minute `unit` (counted like `cur_unit`)."""
    quarter = now.replace(minute=(now.minute // 15) * 15, second=0, microsecond=0)
    return int(quarter.timestamp()) + (unit - cur_unit) * 900


# Less than this isn't worth a follow-up charge (kWh, as of 2026.10.13).
FOLLOW_UP_MIN_KWH = 0.1


def _soft_low_charge(
    forecast: list[float],
    cur_unit: int,
    now: datetime,
    charge_speed_kw: float,
    low_threshold_kwh: float,
    floor_kwh: float,
    minimum_charge_target_kwh: float,
    upper_limit_kwh: float,
    usage: list[float],
    all_price: list[float],
    battery_now_kwh: float,
    high_threshold_kwh: Optional[float],
    buy_price: Optional[list[float]],
    charge_efficiency: float,
    discharge_efficiency: float,
    peak_kwh: Optional[float] = None,
    charge_rates: Optional[list[float]] = None,
    charge_buffer_kwh: float = 0.0,
    min_charge_units: int = 2,
    follow_up: bool = False,
    hold_rates: Optional[list[float]] = None,
    hold_factor: float = 1.0,
    charge_imports: Optional[list[float]] = None,
    deficit: bool = False,
    sun_extra: Optional[list[float]] = None,
    price_ref: Optional[float] = None,
    later_max: "Optional[float | Callable[[int, int], Optional[float]]]" = None,
    blocked_units: Optional[set[int]] = None,
    spare_units: Optional[dict[int, float]] = None,
    floor_by_hour: Optional[list[float]] = None,
) -> Optional[dict]:
    """compute_low_charge_plan in solar deficit mode (as of v0.5.13), with
    the surplus minimum as the hard floor below the deficit minimum - see
    its `floor_kwh`. Returns the plan, or None when nothing dips below the
    floor or the deficit minimum at all (the caller then reports inactive).

    Dips below the deficit minimum are taken in order; the first that needs
    a charge is planned:
    - hard part: from its lowest point up to the floor - always, uncapped,
      deadline the first hour it would cross the floor;
    - soft part: from there up to the deficit minimum (plus the Safety
      buffer) - only what fits under 100% at the forecast peak, deadline
      the dip's lowest point (as of 2026.10.8; it used to be the end of
      the dip, so part of it could be bought after the lowest point, when
      it no longer lifts anything) unless the hard part's deadline is
      earlier.
    A dip below the floor fills up to what fits under 100% at the peak
    (headroom), like the one-threshold plan. A dip only in the band charges
    just what's missing (as of 2026.10.4; it used to fill up too), rounded
    up to the minimum charge target when that fits, skipped when not; a dip
    that then has nothing to do passes on to the next one.

    `follow_up` (as of 2026.10.13, see compute_low_charge_plan): dips count
    from the deficit minimum + Safety buffer, and a band-only dip charges
    what's missing without the minimum charge target (at least
    FOLLOW_UP_MIN_KWH)."""
    n = len(forecast)
    band_top = low_threshold_kwh + max(charge_buffer_kwh, 0.0) if follow_up else low_threshold_kwh
    band_top_level = low_threshold_kwh + max(charge_buffer_kwh, 0.0)  # what a charge lifts to
    units_to_next_hour = 4 - (now.minute // 15)
    future_peak = peak_kwh if peak_kwh is not None else (max(forecast) if forecast else upper_limit_kwh)
    headroom = max(upper_limit_kwh - future_peak, 0.0)
    skipped = None
    h = 0
    while h < n:
        if forecast[h] >= band_top:
            h += 1
            continue
        dip_start = h
        dip_end = n
        for k in range(dip_start + 1, n):
            if forecast[k] >= band_top:
                dip_end = k
                break
        h = dip_end
        dip = forecast[dip_start:dip_end]
        dip_min = min(dip)
        # the hour of the lowest point: what's bought for this dip has to
        # be in by then - a charge after it doesn't lift the lowest point
        # (as of 2026.10.8)
        bottom = dip_start + dip.index(dip_min)
        # (2026.12.14) the emergency reserve makes the floor differ per hour
        dip_floor = [_floor_at(floor_kwh, floor_by_hour, dip_start + i) for i in range(len(dip))]
        hard_index = next((dip_start + i for i, v in enumerate(dip) if v < dip_floor[i]), None)
        need_hard = max(max(f - v for f, v in zip(dip_floor, dip)), 0.0)
        if dip_start == 0 and need_hard <= 0 and dip[0] <= dip_min:
            # The battery is in the band right now, at the lowest point of
            # this dip, and only goes up from here on its own (the sun, as a
            # rule): nothing a charge could still improve - and no reason to
            # buy right away at whatever the price is now (as of 2026.10.3).
            continue
        need_soft = max(low_threshold_kwh + max(charge_buffer_kwh, 0.0) - dip_min - need_hard, 0.0)
        # What fits is measured on the highest level from the latest moment
        # the charge could still go in (the dip's lowest point, or the last
        # quarter with a known price) - a peak before it, like this
        # afternoon's when the dip is tomorrow night, doesn't limit a charge
        # that comes after it (as of 2026.10.4). The window is then placed
        # where it fits.
        latest_hour = hard_index if hard_index is not None else bottom
        hour0_unit = cur_unit - (now.minute // 15)
        price_hours = (len(buy_price if buy_price is not None else all_price) - hour0_unit) // 4 - 1
        latest_hour = max(min(latest_hour, price_hours), 0)
        later = forecast[latest_hour:]
        band_headroom = max(upper_limit_kwh - max(later), 0.0) if later else headroom
        soft_capped = min(need_soft, max(band_headroom - need_hard, 0.0))
        rounded_up_to_minimum = False
        if need_hard > 0:
            # below the floor: what's missing up to the floor and the band
            # (as of 2026.10.7 no longer filled up to 100% at the peak)
            target_kwh = need_hard + soft_capped
            if target_kwh < minimum_charge_target_kwh and not follow_up:
                room = (high_threshold_kwh - future_peak) if high_threshold_kwh is not None else minimum_charge_target_kwh
                rounded = max(target_kwh, min(minimum_charge_target_kwh, room))
                rounded_up_to_minimum = rounded > target_kwh
                target_kwh = rounded
        else:
            # only the band (as of 2026.10.4): just what's missing - rounded
            # up to the minimum charge target if that still fits under 100%
            # at the peak, skipped if not - not filled up to the peak
            target_kwh = soft_capped
            if follow_up:
                # the rest of a charge that already ran: just what's missing
                minimum_needed = FOLLOW_UP_MIN_KWH
            else:
                minimum_needed = minimum_charge_target_kwh
                if target_kwh < minimum_charge_target_kwh and band_headroom >= minimum_charge_target_kwh:
                    target_kwh = minimum_charge_target_kwh
                    rounded_up_to_minimum = True
            if target_kwh < minimum_needed or target_kwh <= 0:
                if skipped is None:
                    skipped = {
                        "deficit_kwh": round(need_soft, 3),
                        "fits_kwh": round(soft_capped, 3),
                        "dip_min_kwh": round(dip_min, 3),
                    }
                continue
        target_kwh = round(target_kwh, 3)

        if hard_index is not None:
            deadline_offset = units_to_next_hour + hard_index * 4
        else:
            deadline_offset = units_to_next_hour + bottom * 4
        breach_unit = cur_unit + deadline_offset

        relevant_usage = usage[0 : (hard_index if hard_index is not None else dip_start) + 1]
        avg_usage_kwh = sum(relevant_usage) / len(relevant_usage) if relevant_usage else 0
        avg_usage_per_unit = avg_usage_kwh / 4
        effective_charge_per_unit = max((charge_speed_kw / 4 - avg_usage_per_unit) * charge_efficiency, 0.1)
        units_needed = max(math.ceil(target_kwh / effective_charge_per_unit), 1)

        buy = buy_price if buy_price is not None else all_price
        search_end = min(breach_unit, len(buy))
        best_start = _best_price_window(buy, cur_unit, search_end, units_needed, cheapest=True)
        plan = {
            "active": True,
            "deficit_kwh": round(need_hard + need_soft, 3),
            "hard_deficit_kwh": round(need_hard, 3),
            "soft_deficit_kwh": round(need_soft, 3),
            "soft_capped": soft_capped < need_soft,
            "floor_kwh": round(floor_kwh, 3),
            "dip_min_kwh": round(dip_min, 3),
            "target_kwh": target_kwh,
            "rounded_up_to_minimum": rounded_up_to_minimum,
            "avg_home_load_kw": round(avg_usage_kwh, 3),
            "effective_charge_per_unit": round(effective_charge_per_unit, 4),
            "grid_rate_per_unit": round(charge_speed_kw / 4 * charge_efficiency, 4),
            "discharge_efficiency": discharge_efficiency,
            "units_needed": units_needed,
            "breach_unit": breach_unit,
            "start_unit": best_start,
            "end_unit": best_start + units_needed,
            "target_energy_kwh": round(battery_now_kwh + target_kwh, 3),
            "target_reached": False,
        }
        if charge_rates is not None:
            # As of 2026.10.6: the cheapest quarters, in blocks - below the
            # floor each part before it's needed (hard), the band before
            # the dip's lowest point (as of 2026.10.8), and only where it
            # fits under 100%.
            hour0_unit = cur_unit - (now.minute // 15)
            requirements: list[tuple[int, float, bool]] = []
            if need_hard > 0:
                envelope = 0.0
                for h in range(dip_start, dip_end):
                    envelope = max(envelope, dip_floor[h - dip_start] - forecast[h])
                    if envelope > 0:
                        requirements.append((hour0_unit + 4 * (h + 1), round(envelope, 4), True))
            requirements.append((hour0_unit + 4 * (bottom + 1), target_kwh, False))
            # the lowest point of the whole horizon (as of 2026.10.19): the
            # later dips too - below the floor as hard parts, the band as
            # soft parts (only what fits under 100%), each before its hours
            total_kwh, later = _later_dips(
                forecast, dip_end, band_top_level, floor_kwh, target_kwh, need_hard, hour0_unit, floor_by_hour,
            )
            requirements += later

            holds: list[int] = []

            def schedule(reqs: list[tuple[int, float, bool]]) -> list[int]:
                holds.clear()
                return _schedule_charge(
                    reqs, charge_rates, buy, all_price, cur_unit, len(buy), charge_imports or charge_speed_kw / 4,
                    charge_efficiency, max(min_charge_units, 1), forecast, hour0_unit, upper_limit_kwh,
                    hold_rates=hold_rates, hold_factor=hold_factor, holds_out=holds, deficit=deficit,
                    price_ref=price_ref, later_max=later_max, blocked_units=blocked_units, spare_units=spare_units,
                )

            if follow_up:
                # the rest of a charge in blocks (follow-up, as of 2026.10.34):
                # only what keeps the dip at the deficit minimum itself is due
                # by its lowest point; the Safety buffer on top comes with the
                # next charge, in its cheaper quarters, by the end of the known
                # prices - and only where it fits under 100%: when it doesn't
                # (the sun fills the battery after it anyway), it isn't bought.
                # Up to then all of it was due by the dip: 0.2 kWh into the
                # buffer the next morning forced a 3.5 kWh block before it,
                # dearer than the charge the same afternoon.
                relaxed = [r for r in requirements if r[2] and r not in later]
                strict_kwh = min(target_kwh, max(low_threshold_kwh - dip_min, 0.0))
                if strict_kwh > 1e-6:
                    relaxed.append((hour0_unit + 4 * (bottom + 1), round(strict_kwh, 4), False))
                relaxed.append((hour0_unit + 4 * n, target_kwh, False))
                units = schedule(relaxed + later)
            else:
                units = schedule(requirements)
            grid = _grid_use_fields(holds, hold_rates)
            hold_map = dict(zip(grid.get("grid_units", []), grid.get("grid_unit_kwh", [])))
            blocks = _charge_blocks(units, charge_rates, max(total_kwh - grid.get("grid_kwh", 0.0), 0.0), forecast,
                                    battery_now_kwh, cur_unit, hour0_unit, upper_limit_kwh, holds=hold_map,
                                    floor_kwh=low_threshold_kwh + max(charge_buffer_kwh, 0.0),
                                    sun_extra=sun_extra)
            if not blocks:
                if need_hard > 0 or grid:
                    return {"active": False, "breach_unit": breach_unit, "deferred_kwh": target_kwh, **grid}
                if skipped is None:
                    skipped = {"deficit_kwh": round(need_soft, 3), "fits_kwh": 0.0, "dip_min_kwh": round(dip_min, 3)}
                continue
            plan.update(_blocks_plan(blocks, target_kwh))
            plan.update(grid)
            plan["lowest_kwh"] = round(min(forecast), 3)
            plan["horizon_target_kwh"] = total_kwh
        return plan
    if skipped is not None:
        return {"active": False, "breach_unit": 999999, "soft_skipped": skipped}
    return None


# How much more (EUR/kWh) a sale before an overflow has to earn than the
# price the sun would export that energy at during the overflow (as of
# 2026.10.10) - below that the overflow is simply left to the grid.
OVERFLOW_SALE_MARGIN = 0.02


def compute_high_discharge_plan(
    prev: Optional[dict],
    cur_unit: int,
    forecast_with_spike: list[float],
    now: datetime,
    discharge_speed_kw: float,
    high_threshold_kwh: float,
    low_threshold_kwh: float,
    usage: list[float],
    all_price: list[float],
    planning_horizon_hours: int,
    battery_now_kwh: float,
    suppress_new: bool = False,
    safety_buffer_kwh: float = 0.0,
    sale_target_kwh: Optional[float] = None,
    discharge_efficiency: float = 1.0,
    replan: bool = False,
    capacity_kwh: Optional[float] = None,
    min_sale_units: int = 2,
    max_discharge_kw: Optional[float] = None,
    floor_by_hour: Optional[list[float]] = None,
) -> dict:
    """`min_sale_units` (as of 2026.10.10): the shortest sale block in
    quarters (the coordinator passes the Minimum charge duration). A sale
    goes into the priciest quarters before the breach, possibly in several
    blocks; the first block is the plan's window, `blocks` lists them all.

    `capacity_kwh` (as of 2026.10.10): 100%. With a max SOC above it, a
    sale before an overflow has to earn clearly more than the overflow
    hours' price, or the overflow goes to the grid and the surplus that's
    left is sold before the next one (`overflow_to_grid` lists what was
    left to the grid). None = always sell before the first overflow.

    `sale_target_kwh` (as of v0.3.2) is where a sale brings the forecast
    peak down to: the coordinator passes 100% of capacity. The HIGH
    threshold (max SOC, e.g. 110%) is still what triggers a sale, but once
    triggered it sells the peak down to 100% rather than to just under the
    threshold - so a 110% max SOC means a sale is always at least ~10% of
    capacity, never a tiny 0.2 kWh one. If max SOC is set below 100%, the
    threshold itself stays the target (min of the two). None = the high
    threshold (the pre-0.3.2 behaviour).

    `safety_buffer_kwh` (the "Safety buffer" setting, % of capacity,
    converted to kWh by the coordinator - as of v0.2.17) is kept on top of
    the low threshold when selling: a sale is capped so the forecast never
    drops below low_threshold_kwh + safety_buffer_kwh after it. Selling
    right down to the bare low threshold (what a buffer of 0 gives) means
    any forecast error - a bit more evening usage, a bit less morning
    solar - pushes the battery under the threshold and makes the low charge
    plan buy energy back, possibly energy it just sold. (v0.2.9-v0.2.16
    used the Minimum charge target as this floor; that setting is now only
    the smallest amount a charge buys.)

    `suppress_new` blocks scheduling a brand-new discharge window - used
    when the full-charge plan is relying on a future solar peak (or is
    actively charging/holding) to reach/hold the same high_threshold_kwh
    ceiling this function would otherwise sell surplus down from. This
    plan's own peak-scan only looks `planning_horizon_hours` ahead (a few
    days by default) and has no idea the full-charge plan exists, so
    without this it could sell off exactly the surplus energy a much
    longer-horizon full-charge peak-scan (compute_full_charge_plan, which
    scans the whole ~5-day forecast) is counting on to reach that peak for
    free - see coordinator.py for how the two are wired together. Checked
    *after* the lock-in check below, so a discharge window already in
    progress finishes normally rather than being cut off mid-window; only
    scheduling a *new* one is blocked. Left at its default (False), nothing
    changes from before this parameter existed.

    `replan` (as of v0.5.12): a setting changed since the last cycle, so a
    window that's already running is not kept but planned afresh from now.
    """
    prev = prev or {"active": False}
    if not replan and prev.get("active") and prev.get("start_unit", -1) <= cur_unit < prev.get("end_unit", -1):
        # Live-target early stop (Timo's proposal, mirroring
        # compute_low_charge_plan above): units_needed is always rounded UP
        # to a whole 15-minute unit at the full configured discharge rate,
        # so a small surplus (e.g. a live report: 0.96 kWh target against a
        # 10kW discharge speed) finishes well before the unit's 15 minutes
        # are up, and continuing to discharge at full rate for the rest of
        # the window sells off far more stored energy than the surplus
        # calculation ever called for. target_energy_kwh (set once below,
        # always genuinely "now" for the same reason described in
        # compute_low_charge_plan) gives compute_system_status a second
        # stop condition alongside the existing end_unit timeout - whichever
        # comes first. target_reached latches permanently once crossed, so
        # a setpoint readback dip right after stopping can't flip this back
        # to "Actief"/"Start discharge" and reopen the session.
        if not prev.get("target_reached") and battery_now_kwh <= prev.get("target_energy_kwh", float("-inf")):
            updated = dict(prev)
            updated["target_reached"] = True
            return updated
        return prev
    if suppress_new:
        return {"active": False, "breach_unit": 999999, "suppressed_by_full_charge": True}

    forecast = forecast_with_spike[0 : planning_horizon_hours + 1]
    discharge_per_unit = discharge_speed_kw / 4
    hour0_unit = _hour0_start_unit(cur_unit, now)
    units_to_next_hour = 4 - (now.minute // 15)

    # A sale before an overflow only pays when it earns clearly more than
    # what the sun would get for that energy anyway (as of 2026.10.10): the
    # battery can't go above 100%, so without the sale the excess solar
    # simply goes to the grid at that hour's price. When the best moment
    # before the overflow isn't worth more than that (a live dump: a sale at
    # 16:30 for ~0.13 while the overflow would export at ~0.125 and the
    # evening went to 0.24), the overflow is left to the grid and the
    # remaining surplus is sold before the NEXT overflow - e.g. on tonight's
    # peak. Needs the capacity, a max SOC above 100% and the prices of the
    # overflow hours; otherwise the sale stays before the first overflow.
    skipped: list[dict] = []
    search_from = cur_unit
    hour_from = 0
    plan = None
    for _ in range(4):
        plan = _high_discharge_sale(
            forecast, hour_from, search_from, cur_unit, hour0_unit, units_to_next_hour, discharge_per_unit,
            high_threshold_kwh, low_threshold_kwh, usage, all_price, battery_now_kwh, safety_buffer_kwh,
            sale_target_kwh, discharge_efficiency, min_sale_units, _max_per_unit(max_discharge_kw), floor_by_hour,
        )
        if plan is None or capacity_kwh is None or capacity_kwh >= high_threshold_kwh:
            break
        episode = _overflow_episode(forecast, battery_now_kwh, capacity_kwh, hour0_unit, all_price)
        if episode is None or episode["first_hour"] > plan["breach_hour"]:
            break
        if plan["window_price"] >= episode["price"] + OVERFLOW_SALE_MARGIN:
            break
        skipped.append(
            {
                "start_unit": hour0_unit + 4 * episode["first_hour"],
                "end_unit": hour0_unit + 4 * episode["end_hour"],
                "kwh": round(episode["kwh"], 3),
                "price": round(episode["price"], 4),
                "sale_price_before": round(plan["window_price"], 4),
            }
        )
        forecast = episode["after"]
        hour_from = episode["end_hour"]
        search_from = max(search_from, hour0_unit + 4 * episode["end_hour"])
        plan = None
    if plan is None:
        out = {"active": False, "breach_unit": 999999}
        if skipped:
            out["overflow_to_grid"] = skipped
        return out
    plan.pop("breach_hour")
    plan.pop("window_price")
    plan["target_energy_kwh"] = round(battery_now_kwh - plan["block_kwh"], 3)
    plan["target_reached"] = False
    if skipped:
        plan["overflow_to_grid"] = skipped
    return plan


def _overflow_episode(
    forecast: list[float], start_kwh: float, capacity_kwh: float, hour0_unit: int, sell: list[float]
) -> Optional[dict]:
    """The first stretch of hours in which the (unclipped) forecast would
    push the battery over 100%: first_hour, end_hour (the first hour after
    it), the kWh that would go to the grid, their spill-weighted sell price,
    and `after` - the forecast with that overflow gone to the grid (held at
    100% during it, every hour after it lower by the spilled kWh; later
    overflows are left in, to be found again). None when nothing overflows
    or the overflow hours' prices aren't known yet."""
    first = None
    end = len(forecast)
    level = start_kwh
    prev_raw = start_kwh
    spilled = 0.0
    value = 0.0
    for h, raw in enumerate(forecast):
        level += raw - prev_raw
        prev_raw = raw
        spill = level - capacity_kwh
        if spill > 1e-6:
            if first is None:
                first = h
            prices = [sell[u] for u in range(hour0_unit + 4 * h, hour0_unit + 4 * h + 4) if 0 <= u < len(sell)]
            if len(prices) < 4:
                return None
            spilled += spill
            value += spill * sum(prices) / 4
            level = capacity_kwh
        elif first is not None:
            end = h
            break
    if first is None or spilled <= 1e-6:
        return None
    after = [
        round(min(v, capacity_kwh), 3) if h < end else round(v - spilled, 3) for h, v in enumerate(forecast)
    ]
    return {"first_hour": first, "end_hour": end, "kwh": spilled, "price": value / spilled, "after": after}


def _high_discharge_sale(
    forecast: list[float],
    hour_from: int,
    search_from: int,
    cur_unit: int,
    hour0_unit: int,
    units_to_next_hour: int,
    discharge_per_unit: float,
    high_threshold_kwh: float,
    low_threshold_kwh: float,
    usage: list[float],
    all_price: list[float],
    battery_now_kwh: float,
    safety_buffer_kwh: float,
    sale_target_kwh: Optional[float],
    discharge_efficiency: float,
    min_block_units: int = 1,
    max_per_unit: float = math.inf,
    floor_by_hour: Optional[list[float]] = None,
) -> Optional[dict]:
    """compute_high_discharge_plan's sale for the first hour from
    `hour_from` on where `forecast` goes over the high threshold, in a
    window starting at `search_from` or later; None when there's nothing to
    sell. Carries `breach_hour` and `window_price` for the caller."""


    hour_index = None
    for h in range(hour_from, len(forecast)):
        if forecast[h] > high_threshold_kwh:
            hour_index = h
            break

    if hour_index is None:
        return None

    breach_offset_units = units_to_next_hour + (hour_index * 4)
    breach_unit = cur_unit + breach_offset_units
    future_peak = max(forecast[hour_from:]) if forecast[hour_from:] else high_threshold_kwh
    target_peak_kwh = high_threshold_kwh if sale_target_kwh is None else min(sale_target_kwh, high_threshold_kwh)
    raw_surplus = round(future_peak - target_peak_kwh, 3)
    if raw_surplus <= 0:
        return None

    relevant_usage = usage[0 : hour_index + 1]
    avg_usage_kwh = sum(relevant_usage) / len(relevant_usage) if relevant_usage else 0
    avg_usage_per_unit = avg_usage_kwh / 4
    # Battery side: the sale (discharge speed) plus the house, divided by
    # the discharge efficiency (as of v0.4.3) - at most the battery's own
    # max discharge speed (as of 2026.10.27: the speed is a grid setpoint)
    effective_discharge_per_unit = min(discharge_per_unit + avg_usage_per_unit, max_per_unit) / discharge_efficiency
    search_end = min(breach_unit, len(all_price))
    sale_floor_kwh = low_threshold_kwh + max(safety_buffer_kwh, 0.0)
    if search_from >= search_end:
        return None

    # The priciest quarters before the breach, in blocks (as of 2026.10.10;
    # one window until then) - each part only where the forecast stays at or
    # above the floor (low threshold + Safety buffer) from that quarter on,
    # since a sale lowers every hour after it. That also covers what the
    # single window needed two searches for (a pricey slot before a low point
    # vs. a cheaper one after it that can sell more): every quarter is
    # checked against the low points after it on its own. Whatever can't be
    # sold safely is left for a later sale.
    # The emergency reserve (as of 2026.12.14), where it's higher than that
    # floor: the hour counts as that much lower.
    sale_base = [v - (_floor_at(sale_floor_kwh, floor_by_hour, h) - sale_floor_kwh) for h, v in enumerate(forecast)]
    units, assigned = _schedule_sale(
        raw_surplus, effective_discharge_per_unit, all_price, search_from, search_end, max(min_block_units, 1),
        sale_base, hour0_unit, sale_floor_kwh,
    )
    if not units:
        return None
    surplus = round(sum(assigned.values()), 3)
    if surplus <= 0:
        return None
    blocks = _sale_blocks(units, assigned, forecast, battery_now_kwh, cur_unit, hour0_unit)
    first = blocks[0]
    first_hour = min(max((units[0] - hour0_unit) // 4, 0), len(forecast) - 1)
    # the lowest forecast point from the sale on (before the sale), as before
    low_point_after_sale = min(forecast[first_hour:])
    sold_value = sum(all_price[u] * e for u, e in assigned.items())

    return {
        "active": True,
        "surplus_kwh": surplus,
        "target_kwh": surplus,
        "avg_home_load_kw": round(avg_usage_kwh, 3),
        "effective_discharge_per_unit": round(effective_discharge_per_unit, 4),
        # what the grid sale takes out per 15 minutes, on top of solar/usage -
        # for drawing it in the forecast (as of 2026.10.3)
        "grid_rate_per_unit": round(discharge_per_unit / discharge_efficiency, 4),
        "discharge_efficiency": discharge_efficiency,
        "capped_by_low_limit": surplus < raw_surplus - 1e-6,
        "low_point_after_sale_kwh": round(low_point_after_sale, 3),
        "sale_floor_kwh": round(sale_floor_kwh, 3),
        "sale_target_kwh": round(target_peak_kwh, 3),
        "breach_unit": breach_unit,
        "start_unit": first["start_unit"],
        "end_unit": first["end_unit"],
        "units_needed": first["end_unit"] - first["start_unit"],
        # the first block is the plan's own window (what the status and the
        # stop follow); the rest is planned again once it has run
        "block_kwh": first["kwh"],
        "planned_kwh": surplus,
        "blocks": blocks,
        "breach_hour": hour_index,
        "window_price": sold_value / surplus,
    }


def _schedule_sale(
    amount: float,
    rate: float,
    sell: list[float],
    search_from: int,
    search_end: int,
    min_block_units: int,
    base: list[float],
    hour0_unit: int,
    floor_kwh: float,
) -> tuple[list[int], dict[int, float]]:
    """The priciest quarters in [search_from, search_end) to sell `amount`
    kWh in at `rate` kWh per quarter (battery side), possibly in several
    blocks (as of 2026.10.10). A quarter is only used where the forecast
    stays at or above `floor_kwh` from its hour on with everything chosen
    so far taken out. Blocks shorter than `min_block_units` are lengthened
    into their priciest neighbours, then quarters no longer needed are
    trimmed off. Returns the chosen units (sorted) and the kWh each one
    sells - front-loaded per block, the way the plan runs (full speed until
    the block's amount is out)."""
    n = min(search_end, len(sell))
    chosen: set[int] = set()

    def hour_of(u: int) -> int:
        return max((u - hour0_unit) // 4, 0)

    def removed_by(assign: dict[int, float]) -> list[float]:
        out = [0.0] * len(base)
        for u, e in assign.items():
            for h in range(hour_of(u), len(base)):
                out[h] += e
        return out

    def margin(assign: dict[int, float]) -> float:
        if not assign or not base:
            return float("inf")
        removed = removed_by(assign)
        h0 = min(hour_of(u) for u in assign)
        return min(base[h] - removed[h] for h in range(min(h0, len(base) - 1), len(base))) - floor_kwh

    delivered = 0.0
    removed = [0.0] * len(base)
    taken: dict[int, float] = {}
    while delivered < amount - 1e-6:
        want = min(rate, amount - delivered)
        # lowest forecast level from each hour on, with what's chosen so far
        # taken out - a quarter fits when that minus its own part stays at
        # or above the floor
        suffix = [0.0] * (len(base) + 1)
        suffix[len(base)] = float("inf")
        for h in range(len(base) - 1, -1, -1):
            suffix[h] = min(base[h] - removed[h], suffix[h + 1])
        # what each free quarter can still sell: its share, as far as the
        # floor after it allows (a part of a quarter is fine)
        room = {}
        for u in range(search_from, n):
            if u in chosen:
                continue
            fit = want if not base else min(want, suffix[min(hour_of(u), len(base) - 1)] - floor_kwh)
            if fit >= min(0.05, want) - 1e-9:
                room[u] = fit
        if not room:
            break
        # priciest first; equal price: next to a quarter already taken
        # (fewer blocks), then the earliest
        u = max(room, key=lambda x: (round(sell[x], 6), 1 if (x - 1 in chosen or x + 1 in chosen) else 0, -x))
        e = room[u]
        chosen.add(u)
        taken[u] = e
        for h in range(hour_of(u), len(base)):
            removed[h] += e
        delivered += e
    if not chosen:
        return [], {}

    def runs(units: set[int]) -> list[list[int]]:
        out: list[list[int]] = []
        for u in sorted(units):
            if out and u == out[-1][-1] + 1:
                out[-1].append(u)
            else:
                out.append([u])
        return out

    # lengthen blocks that are too short (into the pricier neighbour)
    for _ in range(len(sell)):
        short = [r for r in runs(chosen) if len(r) < min_block_units]
        if not short:
            break
        grown = False
        for run in short:
            options = [u for u in (run[0] - 1, run[-1] + 1) if search_from <= u < n and u not in chosen]
            if options:
                chosen.add(max(options, key=lambda x: (round(sell[x], 6), x)))
                grown = True
        if not grown:
            break

    # trim what's not needed any more (a block keeps what the greedy pick
    # gave it - its own stop level): blocks that sell nothing, then block
    # edges as long as the rest still holds the block's amount (never below
    # the minimum length)
    def amount_of(run: list[int]) -> float:
        return sum(taken.get(u, 0.0) for u in run)

    for run in runs(chosen):
        if amount_of(run) <= 1e-9:
            chosen -= set(run)
    trimmed = True
    while trimmed:
        trimmed = False
        for run in runs(chosen):
            if len(run) <= min_block_units:
                continue
            need = amount_of(run)
            for u in sorted((run[0], run[-1]), key=lambda x: sell[x]):
                if rate * (len(run) - 1) >= need - 1e-6:
                    # the energy of a trimmed quarter moves to the rest
                    moved = taken.pop(u, 0.0)
                    chosen.discard(u)
                    rest = [x for x in run if x != u]
                    for v in rest:
                        if moved <= 1e-9:
                            break
                        add = min(rate - taken.get(v, 0.0), moved)
                        taken[v] = taken.get(v, 0.0) + add
                        moved -= add
                    trimmed = True
                    break
            if trimmed:
                break

    # each block runs front-loaded (full speed until its amount is out)
    def front(units: set[int], block_amounts: list[float]) -> dict[int, float]:
        out: dict[int, float] = {}
        for run, amount_b in zip(runs(units), block_amounts):
            left = amount_b
            for u in run:
                e = min(rate, max(left, 0.0))
                out[u] = e
                left -= e
        return out

    amounts = [amount_of(r) for r in runs(chosen)]
    assign = front(chosen, amounts)
    for _ in range(4):
        m = margin(assign)
        if m >= -1e-6:
            break
        # moving a block's energy to its start can cross a low point: the
        # earliest block sells that much less
        amounts[0] = max(amounts[0] + m, 0.0)
        assign = front(chosen, amounts)
    # a block's padding quarters stay in it (it runs that long at most);
    # blocks that ended up selling nothing go
    keep: set[int] = set()
    for run in runs(chosen):
        if sum(assign.get(u, 0.0) for u in run) > 1e-9:
            keep |= set(run)
    return sorted(keep), {u: assign.get(u, 0.0) for u in keep}


def _sale_blocks(
    units: list[int], assign: dict[int, float], base: list[float], battery_now_kwh: float, cur_unit: int,
    hour0_unit: int,
) -> list[dict]:
    """The chosen sale quarters as blocks: [{start_unit, end_unit, kwh,
    target_level_kwh}] - kwh what the block sells, target_level_kwh the
    forecast level at its start minus everything sold up to and including
    it (where it stops)."""
    blocks: list[dict] = []
    for u in units:
        if blocks and u == blocks[-1]["end_unit"]:
            blocks[-1]["end_unit"] = u + 1
            blocks[-1]["kwh"] += assign[u]
        else:
            blocks.append({"start_unit": u, "end_unit": u + 1, "kwh": assign[u]})
    sold = 0.0
    for block in blocks:
        level = _level_at(base, battery_now_kwh, cur_unit, hour0_unit, max(block["start_unit"], cur_unit))
        block["target_level_kwh"] = round(level - sold - block["kwh"], 3)
        sold += block["kwh"]
        block["kwh"] = round(block["kwh"], 3)
    return blocks


def _plan_draw_window(
    plan: dict, cur_unit: int, battery_now_kwh: Optional[float], charging: bool
) -> tuple[float, float, float]:
    """(start_unit, end_unit, kWh per unit) to draw a low charge (charging)
    or high discharge plan on top of the forecast. Units may be fractional.

    Two corrections (v0.2.18), both so the chart shows what really happens:

    1. The plan stops on a battery LEVEL (target_energy_kwh), so the
       house's own use during the window counts toward it. The forecast
       line already subtracts that use, so relative to the forecast a sale
       lowers the battery by (amount - house use during it) and a charge
       raises it by (amount + house use). The window is drawn only as long
       as it really runs: amount / effective per-unit rate, which may end
       before end_unit.
    2. A window that's already running (and battery_now_kwh is known)
       draws only what's left - the distance from the battery now to
       target_energy_kwh, from the current unit on - and nothing once
       target_reached. Before, it drew the full rate for every remaining
       unit, which showed a live sale that was ahead of schedule dipping
       below the safety floor at night when it wasn't going to.

    Plans without avg_home_load_kw / effective_*_per_unit (older tests)
    draw exactly as before.
    """
    if not plan.get("active"):
        return 0.0, 0.0, 0.0
    start = plan.get("start_unit", 0)
    end = plan.get("end_unit", 0)
    window_units = max(end - start, 0)
    if window_units <= 0 or cur_unit >= end:
        return 0.0, 0.0, 0.0
    target_kwh = plan.get("target_kwh", 0) or 0
    # What the forecast line already takes out of the battery for the house
    # (divided by the discharge efficiency, as of v0.4.3).
    house_per_unit = (plan.get("avg_home_load_kw") or 0) / 4 / (plan.get("discharge_efficiency") or 1.0)
    effective = plan.get("effective_charge_per_unit" if charging else "effective_discharge_per_unit") or 0

    if start <= cur_unit and battery_now_kwh is not None:
        if plan.get("target_reached"):
            return 0.0, 0.0, 0.0
        target_level = plan.get("target_energy_kwh")
        draw_start = float(cur_unit)
        available = float(end - cur_unit)
        if target_level is None:
            amount = (target_kwh / window_units) * available
        elif charging:
            amount = max(target_level - battery_now_kwh, 0.0)
        else:
            amount = max(battery_now_kwh - target_level, 0.0)
    else:
        draw_start = float(start)
        available = float(window_units)
        amount = target_kwh

    if amount <= 0:
        return 0.0, 0.0, 0.0
    units_used = min(available, amount / effective) if effective > 0 else available
    if units_used <= 0:
        return 0.0, 0.0, 0.0
    house = house_per_unit * units_used
    relative = amount + house if charging else max(amount - house, 0.0)
    return draw_start, draw_start + units_used, relative / units_used


def _level_at(base: list[float], battery_now_kwh: float, cur_unit: int, hour0_unit: int, unit: float) -> float:
    """The forecast level at `unit` (15-minute units from midnight),
    interpolated between now and the hourly points (base[h] = the level at
    the end of hour h)."""
    points = [(float(cur_unit), battery_now_kwh)] + [(float(hour0_unit + 4 * (h + 1)), float(v)) for h, v in enumerate(base)]
    if unit <= points[0][0]:
        return battery_now_kwh
    for (ua, va), (ub, vb) in zip(points, points[1:]):
        if unit <= ub:
            return va + (vb - va) * (unit - ua) / (ub - ua) if ub > ua else vb
    return points[-1][1]


def _plan_draw_levels(
    plan: dict, base: list[float], cur_unit: int, hour0_unit: int, battery_now_kwh: float, charging: bool
) -> Optional[list[float]]:
    """How much a low charge (charging) / high discharge plan adds to /
    takes from the forecast by the end of each hour (as of 2026.10.3), the
    way the plan really runs: the grid charges (or sells) at
    `grid_rate_per_unit` on top of the solar and usage already in the
    forecast, and stops the moment the battery reaches the plan's target
    LEVEL. So solar coming in during a charge window counts toward it (less
    from the grid), as do usage during a sale. Before, the whole amount was
    drawn on top of the solar - a charge in a sunny window showed the
    battery going over 100% while in reality it stops on its target first.

    None for plans without `grid_rate_per_unit` (from before; drawn by
    _plan_draw_window instead)."""
    rate = plan.get("grid_rate_per_unit")
    unit_rates = plan.get("grid_rates")  # per quarter of the window (as of 2026.10.4)
    if not plan.get("active") or not (rate or unit_rates) or plan.get("target_reached"):
        return None if not (rate or unit_rates) else [0.0] * len(base)
    if not charging and plan.get("blocks") and len(plan["blocks"]) > 1:
        # a sale in several blocks (as of 2026.10.10): each takes out its
        # quarters at the grid rate until the battery is at the level it was
        # at when the block started minus the block's amount (the first one
        # may be running: its own target)
        out = []
        done = 0.0
        targets: dict[int, float] = {}
        for h, value in enumerate(base):
            hour_start = hour0_unit + 4 * h
            for i, block in enumerate(plan["blocks"]):
                lo = max(hour_start, block["start_unit"], cur_unit)
                hi = min(hour_start + 4, block["end_unit"])
                if hi <= lo:
                    continue
                if i not in targets:
                    if i == 0 and plan.get("target_energy_kwh") is not None and block["start_unit"] <= cur_unit:
                        targets[i] = float(plan["target_energy_kwh"])
                    else:
                        start = max(block["start_unit"], cur_unit)
                        level = _level_at(base, battery_now_kwh, cur_unit, hour0_unit, start) - done
                        targets[i] = level - float(block.get("kwh", 0) or 0)
                add = (rate or 0.0) * (hi - lo)
                done = min(done + add, max(float(value) - targets[i], done))
            out.append(done)
        return out
    blocks = plan.get("blocks") if charging else None
    if blocks:
        # several blocks (as of 2026.10.6): each adds its quarters' rates up
        # to its own stop level (the first one may be running and locked)
        out = []
        done = 0.0
        for h, value in enumerate(base):
            hour_start = hour0_unit + 4 * h
            for i, block in enumerate(blocks):
                lo = max(hour_start, block["start_unit"], cur_unit)
                hi = min(hour_start + 4, block["end_unit"])
                if hi <= lo:
                    continue
                rates_b = block.get("rates") or []
                add = sum(rates_b[u - block["start_unit"]] for u in range(lo, hi) if 0 <= u - block["start_unit"] < len(rates_b))
                target = float(plan["target_energy_kwh"]) if i == 0 and plan.get("target_energy_kwh") is not None \
                    else float(block["target_level_kwh"])
                done = min(done + add, max(target - float(value), done))
            out.append(done)
        return out
    start = plan.get("start_unit", 0)
    end = plan.get("end_unit", 0)
    draw_start = max(start, cur_unit)
    if end <= draw_start:
        return [0.0] * len(base)
    if (start <= cur_unit or unit_rates) and plan.get("target_energy_kwh") is not None:
        # running - or (2026.10.4) planned with the forecast level at its end,
        # which a window still ahead already is
        target = float(plan["target_energy_kwh"])
    else:
        # a window still ahead: it's planned again right up to its start, so
        # its target is the level then plus (minus) the amount
        amount = float(plan.get("target_kwh") or 0)
        level = _level_at(base, battery_now_kwh, cur_unit, hour0_unit, draw_start)
        target = level + amount if charging else level - amount
    out = []
    done = 0.0
    for h, value in enumerate(base):
        hour_start = hour0_unit + 4 * h
        lo = max(hour_start, draw_start)
        hi = min(hour_start + 4, end)
        if hi > lo:
            if unit_rates:
                add = sum(unit_rates[u - start] for u in range(lo, hi) if 0 <= u - start < len(unit_rates))
            else:
                add = rate * (hi - lo)
            if charging:
                room = max(target - float(value), done)
            else:
                room = max(float(value) - target, done)
            done = min(done + add, room)
        out.append(done)
    return out


def compose_forecast_adjusted(
    base: list[float],
    low: dict,
    high: dict,
    cur_unit: int,
    now: datetime,
    full: Optional[dict] = None,
    upper_limit_kwh: float = 0.0,
    battery_now_kwh: Optional[float] = None,
) -> list[float]:
    """How the low/high plans are drawn (as of v0.2.18) - see
    _plan_draw_window. `battery_now_kwh` lets a window that's already
    running draw only what's really left (the distance to its
    target_energy_kwh, nothing once target_reached) instead of the full
    per-unit rate for every remaining unit. Without it, a running window is
    drawn the old way.

    `full` (the full-charge plan) is optional, keyword-only in practice,
    and defaults to inactive - existing callers/tests that only care about
    the low/high plans can keep calling with just `base`/`low`/`high`/
    `cur_unit`/`now` and get the pre-v0.1.14 behavior unchanged.

    Its "scheduled"/"charging" phases add the energy of every block (as of
    2026.10.33; up to then only its first window's).
    Its "holding" phase is different in kind, not just in when it applies:
    the system deliberately keeps the battery pinned at 100% for the
    balancing wait (`hold_start_unit`..`hold_end_unit`, see
    `compute_full_charge_plan`) rather than drawing it down by the usage
    forecast like every other hour - so those hours are pinned outright to
    `upper_limit_kwh` instead of receiving a delta.

    The low/high plans' own rates are deliberately NOT their
    `effective_charge_per_unit`/`effective_discharge_per_unit` fields -
    those are the full configured rate for a WHOLE 15-minute unit, and
    since `units_needed` always rounds up to at least one whole unit
    (see commit 38/39's overshoot notes in plans.py), that rate times the
    window length is usually MORE than the plan's own genuine
    `target_kwh`. As of commit 39 the real hardware stops early once
    `target_energy_kwh` is reached, so charting the full per-unit rate
    for the whole window paints a deeper swing than what actually
    happens (a live report: a 0.09 kWh discharge target showed up here
    as a ~2.72 kWh drop, an apparent - but not real - undershoot).
    Deriving the rate from `target_kwh` spread evenly over the plan's own
    committed window instead means the total delta by the window's own
    end always equals the plan's real, intended amount, matching the
    live target-energy stop. `compute_full_charge_plan` is unaffected -
    it doesn't have this floor-rounding overshoot (it stops on live SOC,
    not a per-unit target), so its own rate is left as-is.
    """
    full = full or {"active": False, "phase": None}
    hour0_start_unit = _hour0_start_unit(cur_unit, now)
    # every block of a scheduled / charging full charge, not just its first
    # (as of 2026.10.33) - in the base, so the low charge plan's blocks (made
    # on the same forecast, see with_full_charge) stop where they were planned
    base = with_full_charge(base, full, cur_unit, now)
    # the house from the grid (as of 2026.10.41): what stays in the battery
    base = with_grid_use(base, low, cur_unit, now)
    low_levels = high_levels = None
    if battery_now_kwh is not None:
        low_levels = _plan_draw_levels(low, base, cur_unit, hour0_start_unit, battery_now_kwh, charging=True)
        high_levels = _plan_draw_levels(high, base, cur_unit, hour0_start_unit, battery_now_kwh, charging=False)
    low_start, low_end, charge_rate = (
        (0.0, 0.0, 0.0) if low_levels is not None else _plan_draw_window(low, cur_unit, battery_now_kwh, charging=True)
    )
    high_start, high_end, discharge_rate = (
        (0.0, 0.0, 0.0) if high_levels is not None else _plan_draw_window(high, cur_unit, battery_now_kwh, charging=False)
    )


    full_holding = full.get("active") and full.get("phase") == "holding"
    # the planned balancing wait after a scheduled / charging session too
    # (as of 2026.11.14): the battery is held full then
    full_hold_planned = full.get("active") and full.get("phase") in ("scheduled", "charging") and "hold_end_unit" in full
    hold_start = full.get("hold_start_unit", 0) if (full_holding or full_hold_planned) else 0
    hold_end = full.get("hold_end_unit", 0) if (full_holding or full_hold_planned) else 0

    values: list[float] = []
    delta = 0.0
    for h in range(len(base)):
        hour_start = hour0_start_unit + (h * 4)
        hour_end = hour_start + 4
        charge_overlap = max(min(hour_end, low_end) - max(hour_start, low_start), 0.0)
        discharge_overlap = max(min(hour_end, high_end) - max(hour_start, high_start), 0.0)
        delta += (charge_overlap * charge_rate) - (discharge_overlap * discharge_rate)
        value = base[h] + delta
        if low_levels is not None:
            value += low_levels[h]
        if high_levels is not None:
            value -= high_levels[h]
        hold_overlap = max(min(hour_end, hold_end) - max(hour_start, hold_start), 0)
        if hold_overlap > 0:
            # held full: at least the top - not pulled down to it when the
            # (unclipped) forecast is already over it, which the clipping
            # after it turned into a dip of the overshoot (as of 2026.11.15)
            value = max(value, upper_limit_kwh)
        values.append(round(value, 2))
    return values


# ---------------------------------------------------------------------------
# Full charge plan
# ---------------------------------------------------------------------------
# The cell voltage differential (mV) below which the cells count as balanced.
BALANCE_THRESHOLD_MV = 10.0
# as of 2026.11.15: the last part of a full charge goes slower (the charger
# tapers near 100 %) - a session is planned this many quarters longer ...
FULL_TAPER_UNITS = 2
# ... and a charging session whose window ran out with the battery this full
# charges on until it's full (then the balancing wait), at most this long
NEAR_FULL_SOC = 95.0
FULL_GRACE_UNITS = 4


def _full_session_window(
    prices: list[float],
    rates: list[float],
    usage: list[float],
    hour0_unit: int,
    search_start: int,
    search_end: int,
    target_kwh: float,
    charge_efficiency: float,
    hold_units: int,
    taper_units: int = 0,
) -> Optional[tuple[int, int]]:
    """The full charge as one session with its balancing wait right after
    it (as of 2026.11.14): (start unit, charge units) of the cheapest
    stretch of charge quarters (as many as `target_kwh` needs at `rates`,
    what the grid adds per quarter) followed by `hold_units` hold quarters,
    the charge ending by `search_end`. Cost: the charge at buy / charge
    efficiency per kWh added, plus the house's usage over the hold (it
    comes from the grid then - the battery is held full) at buy. A hold
    past the known prices counts at the last known price; the charge units
    never run past them. None when no start fits (the target can't be
    reached before `search_end`)."""
    ce = charge_efficiency if charge_efficiency > 0 else 1.0
    n = min(len(prices), len(rates))
    if n == 0 or target_kwh <= 0:
        return None

    def usage_q(u: int) -> float:
        h = (u - hour0_unit) // 4
        return max(float(usage[h]), 0.0) / 4 if 0 <= h < len(usage) and usage[h] is not None else 0.0

    best: Optional[tuple[float, int, int]] = None
    for start in range(max(search_start, 0), min(search_end, n)):
        got = cost = 0.0
        u = start
        while got < target_kwh - 1e-6 and u < min(search_end, n):
            r = max(float(rates[u]), 0.0)
            got += r
            cost += prices[u] * r / ce
            u += 1
        if got < target_kwh - 1e-6:
            break  # later starts reach even less before the deadline
        # the slower last part (FULL_TAPER_UNITS) and the hold after it: the
        # house from the grid then
        for v in range(u, u + taper_units + hold_units):
            cost += prices[min(v, len(prices) - 1)] * usage_q(v)
        if best is None or cost < best[0] - 1e-9:
            # the slower last part only within the known quarters (as of
            # 2026.11.65): a session that charges up to the last known price
            # ends there - before, its taper quarters lay past the prices
            # and the plan stopped on a missing charge rate
            best = (cost, start, min(u + taper_units, n) - start)
    return (best[1], best[2]) if best else None


def compute_full_charge_plan(
    prev: Optional[dict],
    cur_unit: int,
    now: datetime,
    interval_days: float,
    time_since_days: float,
    soc_now_percent: float,
    max_hold_minutes: float,
    voltage_diff: Optional[float],
    battery_now_kwh: float,
    high_threshold_kwh: float,
    usage: list[float],
    charge_speed_kw: float,
    all_price: list[float],
    battery_forecast: list[float],
    battery_voltage: Optional[float],
    target_voltage: float,
    balance_threshold: float = BALANCE_THRESHOLD_MV,
    buy_price: Optional[list[float]] = None,
    charge_efficiency: float = 1.0,
    replan: bool = False,
    charge_rates: Optional[list[float]] = None,
    min_charge_units: int = 2,
    full_target_kwh: Optional[float] = None,
    later_max: Optional[float] = None,
) -> dict:
    """`full_target_kwh` (as of 2026.12.8): what the charge fills up to (the
    battery's 100 %); `later_max`: the estimate for the night after the known
    prices - while it's set (more than 6 hours of known prices left) a session only
    starts when all of its charge is cheaper, otherwise it waits.

    The charge window is picked by `buy_price` (price + transport, as of
    v0.4.0; defaults to all_price).

    `charge_rates` (as of 2026.10.4): what the grid really adds per quarter
    (the max charge speed minus the sun already charging) - the window is
    made long enough with it, avoiding quarters the sun already fills.

    `replan` (as of v0.5.12): a setting changed since the last cycle, so a
    running charge session is not kept but checked again - is it still
    due, which window is cheapest now. A window found to start right away
    goes straight back to charging (no "scheduled" cycle in between). The
    holding phase (the balancing wait) is never interrupted by it.

    As of 2026.10.14 a scheduled or charging session also counts as a
    replan when it was worked out with another max-SOC level
    (`high_threshold_kwh` - a changed capacity or max SOC), and it ends at
    its own time (`end_at`, epoch) even when a stored plan's day-relative
    units would say otherwise (a plan from another day after a restart).
    The charging phase keeps the block fields, so the first block is what
    the cards and sensors show."""
    prev = prev or {"active": False, "phase": None}
    if prev.get("phase") in ("scheduled", "charging"):
        planned_for = prev.get("high_threshold_kwh")
        if planned_for is not None and abs(float(planned_for) - high_threshold_kwh) > 0.01:
            replan = True
        # (as of 2026.11.15 not while a charging session is nearly full and
        # within its grace - it charges on to full, see below)
        near_full_grace = (
            prev.get("phase") == "charging" and soc_now_percent >= NEAR_FULL_SOC and prev.get("end_at") is not None
            and now.timestamp() < prev["end_at"] + FULL_GRACE_UNITS * 900
        )
        if prev.get("end_at") is not None and now.timestamp() >= prev["end_at"] and not near_full_grace:
            prev = {"active": False, "phase": None, "retry_after_timeout": prev.get("retry_after_timeout", False)}
    if buy_price is not None:
        all_price = buy_price  # only ever used to pick the (buy) window
    is_full = soc_now_percent >= 99.5
    voltage_diff = voltage_diff if voltage_diff is not None else 999.0

    # Third confirmation leg, on top of SOC and the cell voltage
    # differential above: the battery pack's own measured voltage must
    # also have reached its configured full-charge target, minus a small
    # margin (chasing the exact figure to the millivolt is neither
    # realistic nor useful). A missing reading is treated the same
    # conservative way as a missing voltage_diff reading - assume it
    # hasn't been reached yet, never assume it has.
    VOLTAGE_MARGIN = 0.1
    voltage_at_target = battery_voltage is not None and battery_voltage >= (target_voltage - VOLTAGE_MARGIN)
    balance_confirmed_now = is_full and voltage_diff < balance_threshold and voltage_at_target

    # Entering the holding phase, separately, is triggered by *either* of
    # two independent signals - SOC reaching 99.5% (is_full, above) or the
    # battery pack's own measured voltage getting within 1.0V of its
    # configured full-charge target - so a problem with one doesn't block
    # the other. SOC on most BMS/inverter setups is coulomb-counted and can
    # drift over days/weeks (Timo's own report: "sometimes the SOC
    # drifts"); pack voltage is a second, independent way to notice a
    # genuinely full battery even if SOC under- or over-reports. This
    # margin (1.0V) is deliberately much looser than VOLTAGE_MARGIN above
    # (0.1V) - it only needs to catch "the pack is essentially full", not to
    # confirm balance by itself. Deliberately kept separate from `is_full`
    # itself (rather than folded into it) so it can never loosen
    # balance_confirmed_now above: that still requires genuine SOC>=99.5%,
    # since resetting the "days since last full charge" clock on voltage
    # alone - without SOC ever actually confirming full - would be a much
    # bigger, less reversible claim than just deciding it's time to stop
    # pushing more energy in and start holding/watching for balance.
    FULL_VOLTAGE_TRIGGER_MARGIN = 1.0
    voltage_near_full = battery_voltage is not None and battery_voltage >= (target_voltage - FULL_VOLTAGE_TRIGGER_MARGIN)
    should_enter_holding = is_full or voltage_near_full

    # Once a holding attempt times out without ever confirming balance,
    # `retry_after_timeout` carries the instruction "don't shortcut
    # straight back into holding just because SOC still happens to be
    # >=99.5%" forward through every subsequent fresh (phase=None)
    # recomputation - whether that lands back in a quiet wait for a future
    # solar peak or a freshly scheduled grid session - until either a real
    # charging session's own completion earns a clean new attempt (that
    # transition doesn't consult this flag at all), or the interval
    # genuinely resets via balance_confirmed_now succeeding elsewhere.
    retry_after_timeout = bool(prev.get("retry_after_timeout"))

    def _start_holding() -> dict:
        # hold_start_unit/hold_end_unit exist purely for display/forecast
        # purposes (compose_forecast_adjusted pins the battery forecast at
        # 100% across this range, since the system deliberately holds the
        # setpoint there while waiting for the cells to balance) - the
        # actual end of holding is still decided live, by voltage_diff or
        # the max_hold_minutes timeout above, not by this estimate.
        hold_units = max(math.ceil(max_hold_minutes / 15), 1)
        return {
            "active": True,
            "phase": "holding",
            "hold_start": now.isoformat(),
            "hold_start_unit": cur_unit,
            "hold_end_unit": cur_unit + hold_units,
        }

    if prev.get("active") and prev.get("phase") == "holding":
        hold_start = datetime.fromisoformat(prev["hold_start"])
        hold_minutes = round((now - hold_start).total_seconds() / 60, 1)
        if balance_confirmed_now:
            return {"active": False, "phase": None, "balance_confirmed": True}
        if hold_minutes >= max_hold_minutes:
            # Don't force anything further, and don't let the very next
            # fresh evaluation immediately re-enter holding just because
            # SOC still happens to be >=99.5% - defer to the same
            # forward-looking logic used before any charge was ever
            # forced (below): if solar is still expected to carry the
            # battery to a genuine future overshoot, quietly wait for it
            # (still passively checking for balance meanwhile, same as
            # the "not due" path); if not, let the charging logic pick a
            # fresh cheapest window instead. See retry_after_timeout above.
            return {"active": False, "phase": None, "timed_out": True, "retry_after_timeout": True}
        return {
            "active": True,
            "phase": "holding",
            "hold_start": prev["hold_start"],
            "hold_minutes": hold_minutes,
            "hold_start_unit": prev.get("hold_start_unit", cur_unit),
            "hold_end_unit": prev.get("hold_end_unit", cur_unit),
        }

    if prev.get("active") and prev.get("phase") == "charging" and replan:
        if should_enter_holding:
            return _start_holding()
        fresh = compute_full_charge_plan(
            {"active": False, "phase": None}, cur_unit, now, interval_days, time_since_days, soc_now_percent,
            max_hold_minutes, voltage_diff, battery_now_kwh, high_threshold_kwh, usage, charge_speed_kw, all_price,
            battery_forecast, battery_voltage, target_voltage, balance_threshold, buy_price=buy_price,
            charge_efficiency=charge_efficiency, charge_rates=charge_rates, min_charge_units=min_charge_units,
            full_target_kwh=full_target_kwh,  # a running charge isn't stopped to wait for prices
        )
        if fresh.get("active") and fresh.get("phase") == "scheduled" and fresh.get("start_unit", -1) <= cur_unit:
            # still needed, and the cheapest window is now: keep charging
            return compute_full_charge_plan(
                fresh, cur_unit, now, interval_days, time_since_days, soc_now_percent, max_hold_minutes,
                voltage_diff, battery_now_kwh, high_threshold_kwh, usage, charge_speed_kw, all_price,
                battery_forecast, battery_voltage, target_voltage, balance_threshold, buy_price=buy_price,
                charge_efficiency=charge_efficiency, full_target_kwh=full_target_kwh,
            )
        return fresh

    if prev.get("active") and prev.get("phase") == "charging":
        if should_enter_holding:
            return _start_holding()
        if prev.get("start_unit", -1) <= cur_unit < prev.get("end_unit", -1):
            return prev
        # the window ran out just short of full (as of 2026.11.15): charge on
        # to full - then the balancing wait - instead of leaving it at 98 %
        # (installation A, 7 Nov: planned to 04:00, full at 04:27, no hold)
        if (soc_now_percent >= NEAR_FULL_SOC and prev.get("end_unit", -1) <= cur_unit
                < prev.get("end_unit", -1) + FULL_GRACE_UNITS):
            return {**prev, "grace": True}
        # This session's window ran out without reaching full - a real
        # possibility now that a single session's energy is capped (see
        # session_cap_kwh below), for chargers too slow to finish in one
        # window. Stop here and fall through to search for a fresh window
        # below, instead of holding the setpoint on indefinitely regardless
        # of price. time_since_days only resets once is_full genuinely
        # fires, so it's still "due" on the very next cycle and immediately
        # re-plans against the reduced deficit left over from this
        # session's partial charge - this is what actually spreads a
        # too-big-for-one-window full charge across multiple days/sessions,
        # each picking whatever's cheapest when it runs.

    if (
        prev.get("active")
        and prev.get("phase") == "scheduled"
        and not replan
        and prev.get("start_unit", -1) <= cur_unit < prev.get("end_unit", -1)
    ):
        carried = {
            key: prev[key]
            for key in ("block_kwh", "planned_kwh", "blocks", "relying_on_peak_unit", "retry_after_timeout",
                        "high_threshold_kwh", "end_at", "hold_start_unit", "hold_end_unit")
            if key in prev
        }
        # a real charging session starts: it earns a clean attempt at the
        # balancing wait (as of 2026.11.15 the "don't hold again right away"
        # flag of a timed-out hold is cleared here - it kept the battery from
        # holding once this session got it full)
        carried["retry_after_timeout"] = False
        return {
            **carried,
            "active": True,
            "phase": "charging",
            "target_kwh": prev["target_kwh"],
            "deficit_kwh": prev["deficit_kwh"],
            "hold_hour_usage_kwh": prev["hold_hour_usage_kwh"],
            "session_cap_kwh": prev.get("session_cap_kwh", 0.0),
            "effective_charge_per_unit": prev["effective_charge_per_unit"],
            "units_needed": prev["units_needed"],
            "start_unit": prev["start_unit"],
            "end_unit": prev["end_unit"],
            "anchor_kwh": prev.get("anchor_kwh", battery_now_kwh),
            "anchor_unit": prev.get("anchor_unit", prev["start_unit"]),
            "peak_kwh": prev.get("peak_kwh", battery_now_kwh),
        }

    due = time_since_days >= interval_days

    if not due:
        # Passive balance confirmation: even with nothing due, if the
        # battery happens to be sitting genuinely full (solar, most
        # commonly) and already satisfies all three confirmation legs,
        # that's a perfectly good, unforced full+balanced cycle - checked
        # quietly every cycle regardless of `due`, so the caller
        # (coordinator.py) can reset the "days since last full charge"
        # clock without ever entering an active plan or forcing a
        # setpoint. If it never gets there before SOC drops back below
        # 99.5% again, nothing happens - the interval keeps counting
        # toward becoming genuinely due, same as always.
        return {"active": False, "phase": None, "balance_confirmed": balance_confirmed_now}

    if should_enter_holding and not retry_after_timeout:
        return _start_holding()

    # Don't necessarily base the deficit on right now. battery_forecast is
    # an *uncapped* running projection (solar minus usage, no clipping at
    # the battery's real capacity - see forecasting.build_battery_forecast)
    # - find its highest point anywhere in the forecast horizon. If that
    # peak is genuinely in the future (solar expected to raise the battery
    # further before it's needed), there's no point buying grid energy for
    # a gap solar will close for free - anchor the deficit to that peak's
    # own forecasted level instead of today's. The purchased top-up must
    # then be scheduled to *finish by* that peak, not after it: by the time
    # the peak has already passed, the optimal window - where a grid
    # top-up combines with solar's still-rising contribution - is gone, and
    # buying afterwards only fights the declining tail on the far side.
    # `anchor_unit` is therefore used as a deadline (search_end), mirroring
    # the breach_unit deadline pattern already used by
    # compute_low_charge_plan/compute_high_discharge_plan, not as a floor.
    peak_hour_index = 0
    peak_kwh = battery_now_kwh
    for h, level in enumerate(battery_forecast):
        if level is not None and level > peak_kwh:
            peak_kwh = level
            peak_hour_index = h
    hour0_start_unit = _hour0_start_unit(cur_unit, now)
    # what a full charge fills up to (as of 2026.12.8): 100 % (`fill_kwh`,
    # the battery's capacity) - the max SOC above it (`high_threshold_kwh`)
    # only still decides whether a solar peak alone overshoots long enough
    fill_kwh = full_target_kwh if full_target_kwh is not None else high_threshold_kwh

    hold_hour_usage = float(usage[0]) if usage else 0.0
    # Cap a single session's energy commitment at 30x the home's own
    # average hourly consumption over the forecasted next 5 days (120
    # hours of the usage forecast), floored at 4 hours of charging at this
    # charger's speed - see the long note in git history (2026.10.x): it
    # lets a too-big charge on a slow charger spread over several sessions
    # without making a fast charger's session any shorter.
    horizon_hours = min(120, len(usage))
    avg_hourly_usage_5d = sum(usage[:horizon_hours]) / horizon_hours if horizon_hours > 0 else 0.0
    session_cap_kwh = round(avg_hourly_usage_5d * 30, 3)
    min_session_kwh = round(charge_speed_kw * 4, 3)
    session_cap_kwh = max(session_cap_kwh, min_session_kwh)
    charge_per_unit = charge_speed_kw / 4
    avg_usage_per_unit = hold_hour_usage / 4
    hold_units = max(math.ceil(max_hold_minutes / 15), 1)

    def _target(deficit: float) -> float:
        t = max(round(deficit + hold_hour_usage, 3), 0.0)
        return min(t, session_cap_kwh) if session_cap_kwh > 0 else t

    def _pick(target_kwh: float, search_start: int, search_end: int) -> tuple:
        """(start, end, units, kWh per unit, block fields) of the session
        for `target_kwh`, at the real rates when known."""
        effective = max((charge_per_unit - avg_usage_per_unit) * charge_efficiency, 0.1)
        units_needed = max(math.ceil(target_kwh / effective), 1)
        # The flat-price extension below only grows the window into
        # neighbouring units within 8%/EUR 0.02 of its own average price
        # (_extend_flat_price_window) - genuinely flat, still-cheap
        # territory, never the expensive part.
        best_start = _best_price_window(all_price, search_start, search_end, units_needed, cheapest=True)
        fields: dict = {}
        session = None
        if charge_rates is not None:
            # as of 2026.11.14: one session with the balancing wait after it -
            # the charge and the hold (the house from the grid meanwhile) chosen
            # together, see _full_session_window
            session = _full_session_window(
                all_price, charge_rates, usage, hour0_start_unit, search_start, search_end,
                target_kwh, charge_efficiency, hold_units, FULL_TAPER_UNITS,
            )
        if session is not None:
            s0, n0 = session
            blocks = _charge_blocks(list(range(s0, s0 + n0)), charge_rates, target_kwh, battery_forecast,
                                    battery_now_kwh, cur_unit, hour0_start_unit, float("inf"))
            if blocks:
                fields = _blocks_plan(blocks[:1], target_kwh)
                best_start = fields["start_unit"]
                units_needed = fields["units_needed"]
                effective = fields["effective_charge_per_unit"]
                for key in ("target_energy_kwh", "grid_rates"):
                    fields.pop(key, None)
                fields["hold_start_unit"] = best_start + units_needed
                fields["hold_end_unit"] = best_start + units_needed + hold_units
        elif charge_rates is not None:
            # As of 2026.10.6: the cheapest quarters before the deadline, in
            # blocks of at least the Minimum charge duration; the first block is
            # the session, the rest is planned again after it.
            units = _schedule_charge(
                [(search_end, target_kwh, True)], charge_rates, all_price, all_price, search_start, search_end,
                charge_per_unit, charge_efficiency, max(min_charge_units, 1), [], hour0_start_unit, float("inf"),
            )
            blocks = _charge_blocks(units, charge_rates, target_kwh, battery_forecast, battery_now_kwh, cur_unit,
                                    hour0_start_unit, float("inf"))
            if blocks:
                fields = _blocks_plan(blocks, target_kwh)
                best_start = fields["start_unit"]
                units_needed = fields["units_needed"]
                effective = fields["effective_charge_per_unit"]
                for key in ("target_energy_kwh", "grid_rates"):
                    fields.pop(key, None)
        if fields:
            start, end = best_start, best_start + units_needed
        else:
            start, end = _extend_flat_price_window(
                all_price, best_start, best_start + units_needed, min_start=search_start, max_end=search_end
            )
        return start, end, units_needed, effective, fields

    no_buy = {
        "active": False,
        "phase": None,
        "relying_on_peak_unit": None,
        "retry_after_timeout": retry_after_timeout,
    }
    if peak_hour_index > 0:
        # A genuine future solar peak: anchor to it and finish by it (a
        # deadline - after it the optimal window, where a grid top-up adds to
        # solar's still-rising contribution, is gone). The peak reaching the
        # max SOC (a real, sustained overshoot - long enough to finish the
        # balancing on its own) needs nothing bought; live SOC crossing 99.5%
        # still drives the holding phase. relying_on_peak_unit tells the
        # discharge plan not to sell that surplus off before it accumulates
        # (coordinator.py's discharge suppression reads it).
        anchor_kwh = peak_kwh
        anchor_unit = hour0_start_unit + (peak_hour_index * 4)
        search_start, search_end = cur_unit, min(anchor_unit, len(all_price))
        deficit = round(fill_kwh - anchor_kwh, 3)
        if high_threshold_kwh - anchor_kwh <= 0 or deficit <= 0:
            return {**no_buy, "relying_on_peak_unit": anchor_unit}
        target_kwh = _target(deficit)
        start_unit, end_unit, units_needed, effective_charge_per_unit, blocks_fields = _pick(
            target_kwh, search_start, search_end)
    else:
        # No meaningful future rise forecast (e.g. no solar): the deficit is
        # what's missing at the start of the window the charge lands in -
        # ordinary usage until then still moves it. As of 2026.12.8 the
        # window is found with the real rates and the deficit worked out
        # again at its start until the two agree (it used to estimate the
        # window at the grid charge speed - far too short on a slow charger,
        # so the deficit came from a much later, lower point than the
        # window it then picked).
        anchor_kwh, anchor_unit = battery_now_kwh, cur_unit
        search_start, search_end = cur_unit, len(all_price)
        tried: set = set()
        for attempt in range(5):
            deficit = round(fill_kwh - anchor_kwh, 3)
            if deficit <= 0:
                return no_buy
            target_kwh = _target(deficit)
            start_unit, end_unit, units_needed, effective_charge_per_unit, blocks_fields = _pick(
                target_kwh, search_start, search_end)
            h = min(max((start_unit - hour0_start_unit) // 4, 0), len(battery_forecast) - 1) if battery_forecast else 0
            level = battery_forecast[h] if battery_forecast and battery_forecast[h] is not None else battery_now_kwh
            # settled - or flipping between two windows: keep this one with
            # the anchor it was worked out with (an hour later in the forecast
            # can move the cheapest start back and forth)
            if abs(level - anchor_kwh) < 0.05 or round(level, 3) in tried or attempt == 4:
                break
            tried.add(round(anchor_kwh, 3))
            anchor_kwh, anchor_unit = level, hour0_start_unit + h * 4

    # more than 6 hours of known prices left (as of 2026.12.8/.9, like
    # the low charge plan's part after the known prices since 2026.12.5):
    # a charge only when all of it is cheaper than the estimate for the
    # night after the known prices - otherwise it waits for them
    if later_max is not None:
        charge_units = []
        for block in blocks_fields.get("blocks") or [{"start_unit": start_unit, "end_unit": end_unit}]:
            charge_units.extend(range(int(block["start_unit"]), int(block["end_unit"])))
        if any(u >= len(all_price) or all_price[u] is None or all_price[u] >= later_max - 1e-9
               for u in charge_units):
            return {**no_buy, "waiting_for_prices": True, "wait_price": round(later_max, 4)}

    return {
        "active": True,
        "phase": "scheduled",
        "target_kwh": target_kwh,
        "deficit_kwh": deficit,
        "hold_hour_usage_kwh": round(hold_hour_usage, 3),
        "session_cap_kwh": session_cap_kwh,
        "effective_charge_per_unit": round(effective_charge_per_unit, 4),
        "units_needed": units_needed,
        "start_unit": start_unit,
        "end_unit": end_unit,
        "anchor_kwh": round(anchor_kwh, 3),
        "anchor_unit": anchor_unit,
        "peak_kwh": round(peak_kwh, 3),
        # a genuine future peak this session's target is anchored to, so the
        # discharge plan doesn't sell it off before it happens; None for the
        # cheapest-window case
        "relying_on_peak_unit": anchor_unit if peak_hour_index > 0 else None,
        # carried forward unchanged (a legitimate new session starts here)
        "retry_after_timeout": retry_after_timeout,
        # what it was worked out with, and when it ends (as of 2026.10.14)
        "high_threshold_kwh": round(high_threshold_kwh, 3),
        "end_at": _unit_epoch(now, cur_unit, end_unit),
        **blocks_fields,
    }


# ---------------------------------------------------------------------------
# system_status
# ---------------------------------------------------------------------------
def grid_use_now(low: dict, cur_unit: int) -> bool:
    """Whether the house is taken from the grid this quarter (2026.10.41)."""
    return cur_unit in (low.get("grid_units") or [])


def keep_grid_use_quarter(prev: Optional[dict], plan: dict, cur_unit: int) -> dict:
    """A quarter that started with the house from the grid is finished that
    way (as of 2026.11.30), like a running charge window: up to then it was
    decided again every minute, and with the battery nearly full and the sun
    forecast to fill it right up to the top later on, the house went from
    the grid and back every minute or two (whether it still fits under the
    top in every later hour flipped with each small step of the battery
    level). Not when the new plan charges in that quarter."""
    prev = prev or {}
    units = list(prev.get("grid_units") or [])
    if cur_unit not in units or cur_unit in (plan.get("grid_units") or []):
        return plan
    if plan.get("active") and plan.get("start_unit", -1) <= cur_unit < plan.get("end_unit", -1):
        return plan
    kwh = dict(zip(units, prev.get("grid_unit_kwh") or []))
    new = dict(zip(plan.get("grid_units") or [], plan.get("grid_unit_kwh") or []))
    new[cur_unit] = float(kwh.get(cur_unit, 0.0))
    order = sorted(new)
    out = {**plan, "grid_units": order, "grid_unit_kwh": [new[u] for u in order]}
    out["grid_kwh"] = round(sum(out["grid_unit_kwh"]), 3)
    out["grid_kept_unit"] = cur_unit
    return out


def with_grid_use(forecast: list[float], low: dict, cur_unit: int, now: datetime) -> list[float]:
    """The forecast with the quarters the house is taken from the grid
    (2026.10.41): what the battery would have given the house stays in it,
    from the end of that hour on."""
    units = low.get("grid_units") or []
    if not units:
        return forecast
    hour0 = _hour0_start_unit(cur_unit, now)
    out = list(forecast)
    for u, kwh in zip(units, low.get("grid_unit_kwh") or []):
        if u < cur_unit:
            continue
        for h in range(max((u - hour0) // 4, 0), len(out)):
            out[h] += kwh
    return [round(v, 3) for v in out]


def solar_export_units(
    net: list[float], cur_unit: int, now: datetime, full_unit: Optional[int], all_price: list[float],
    today_units: int = 96, neg: Optional[dict] = None,
) -> list[int]:
    """The quarters solar export is expected (as of 2026.10.41, for the
    charts): the same rule as the Status, on the forecast - solar left over
    that hour, the battery reaching 100% later today, and the price higher
    than every price from then until that moment; plus the negative price
    plan's solar export window. A forecast: the Status decides live.
    `full_unit` (as of 2026.11.3): when the sun alone takes the battery over
    the max SOC."""
    out: set[int] = set()
    if neg and neg.get("active"):
        out.update(range(max(neg.get("solar_export_start_unit", 0), cur_unit), neg.get("solar_export_end_unit", 0)))
    if full_unit is not None and cur_unit < full_unit < today_units:
        hour0 = _hour0_start_unit(cur_unit, now)
        for u in range(cur_unit, full_unit):
            h = (u - hour0) // 4
            if h >= len(net) or net[h] is None or net[h] <= 0 or u >= len(all_price):
                continue
            ahead = all_price[u + 1 : full_unit + 1]
            if ahead and all_price[u] > max(ahead):
                out.add(u)
    return sorted(out)


# a sent setpoint counts as a charge/discharge from this many W (2026.11.39)
SENT_ENGAGED_MIN_W = 100.0


def compute_system_status(*args, **kwargs) -> str:
    """The Status sensor's state - see compute_system_status_and_action."""
    return compute_system_status_and_action(*args, **kwargs)[0]


def compute_system_status_and_action(
    setpoint_w: float,
    idle_setpoint_w: float,
    cur_unit: int,
    full: dict,
    neg: dict,
    spike: dict,
    low: dict,
    high: dict,
    battery_now_kwh: float,
    low_threshold_kwh: float,
    charge_speed_kw: float,
    discharge_speed_kw: float,
    all_price: list[float],
    full_unit: Optional[int] = None,
    solar_surplus_now: bool = False,
    today_units: int = 96,
    solar_export: bool = True,
    sent_w: Optional[float] = None,
) -> tuple[str, str]:
    """The Status (what the dashboard and an external automation see) plus
    the control action behind it (control.ACTION_*), which direct control
    turns into a setpoint. The action is decided by the same branch as the
    Status, but never depends on the setpoint readback: "Actief" means
    "keep charging" in a charge window and "keep discharging" in a discharge
    window, which a Status string alone can't tell apart.

    `full_unit` / `solar_surplus_now` (as of 2026.10.3): the quarter the
    forecast reaches 100% (None if it doesn't) and whether solar exceeds
    usage right now - for "Solar export", see below.

    `solar_export` (as of 2026.10.43): whether solar export can be steered
    (the battery's power sensor is set). Without it there's no "Solar
    export" at all - up to then it was a label only: "Standby".

    `full_unit` (as of 2026.11.3): the quarter the sun alone - the forecast
    without any plan - takes the battery over the max SOC; a battery that
    only gets full through a grid charge never gives "Solar export".

    `sent_w` (as of 2026.11.39): with direct control, the setpoint ESS
    Manager itself sent last (W, + = charge). "Actief" then also means the
    readback holds at least half of that - a charge that's deliberately
    below the charge speed (the night limit, a car on the same grid) is
    applied all the same. Up to 2026.11.38 only half of the charge
    (discharge) speed counted, so a night-limited charge stayed "Start
    charge" all night.
    """
    status, action = _compute_system_status_raw(
        setpoint_w,
        idle_setpoint_w,
        cur_unit,
        full,
        neg,
        spike,
        low,
        high,
        battery_now_kwh,
        low_threshold_kwh,
        charge_speed_kw,
        discharge_speed_kw,
        all_price,
        sent_w=sent_w,
    )
    # The full-charge plan can quietly decide there's nothing to buy because
    # a genuine future solar peak will reach the overshoot ceiling on its
    # own (see compute_full_charge_plan's deficit<=0 "skip" branch) -
    # relying_on_peak_unit flags this even though full.active stays False,
    # since nothing is actually scheduled. Without surfacing it, the
    # entities card just shows plain "Standby" with no indication a full
    # charge is being planned around that peak at all. Only replaces a
    # genuine "Standby" (nothing else going on) - never overrides a real
    # in-progress action from another plan.
    if action == ACTION_SOLAR_EXPORT and not solar_export:
        # the negative price plan's export window, not steerable: nothing to do
        return "Standby", ACTION_IDLE
    if status == "Standby" and not full.get("active") and full.get("relying_on_peak_unit") is not None:
        return "Awaiting solar (full charge)", ACTION_IDLE
    # "Solar export" (as of 2026.10.3): with nothing else going on, solar
    # left over right now, and the sun alone taking the battery over the max
    # SOC later today (as of 2026.11.3 - `full_unit`; up to then 100% on the
    # forecast with the plans, so a grid charge could fill it), sending it to
    # the grid now pays more than storing it when the price now is higher
    # than every price from now until that moment. A label only - the action stays idle. (Up to 2026.10.2 it also
    # needed a planned sale at high SOC today, the battery within 1 kWh of
    # the low threshold, and compared with the price at the max SOC crossing
    # only.)
    if (
        solar_export
        and status == "Standby"
        and solar_surplus_now
        and full_unit is not None
        and cur_unit < full_unit < today_units
    ):
        ahead = all_price[cur_unit + 1 : full_unit + 1]
        price_now = all_price[cur_unit] if cur_unit < len(all_price) else None
        if ahead and price_now is not None and price_now > max(ahead):
            # (as of 2026.10.41 steered: the battery keeps charging at
            # SOLAR_EXPORT_BATTERY_W, the rest goes to the grid)
            return "Solar export", ACTION_SOLAR_EXPORT
    return status, action


def _compute_system_status_raw(
    setpoint_w: float,
    idle_setpoint_w: float,
    cur_unit: int,
    full: dict,
    neg: dict,
    spike: dict,
    low: dict,
    high: dict,
    battery_now_kwh: float,
    low_threshold_kwh: float,
    charge_speed_kw: float,
    discharge_speed_kw: float,
    all_price: list[float],
    sent_w: Optional[float] = None,
) -> tuple[str, str]:
    is_idle = abs(setpoint_w - idle_setpoint_w) < 50
    charge_engaged_at = charge_speed_kw * 1000 * 0.5
    discharge_engaged_at = discharge_speed_kw * 1000 * 0.5
    # applied = the readback holds at least half of what was sent (as of
    # 2026.11.39, see compute_system_status_and_action) - never stricter
    # than half the speed, so nothing that read "Actief" before reads
    # "Start charge" now
    if sent_w is not None and sent_w >= SENT_ENGAGED_MIN_W:
        charge_engaged_at = min(charge_engaged_at, sent_w * 0.5)
    if sent_w is not None and sent_w <= -SENT_ENGAGED_MIN_W:
        discharge_engaged_at = min(discharge_engaged_at, -sent_w * 0.5)

    if full.get("active") and full.get("phase") in ("charging", "holding"):
        # Charging and holding (the balancing wait at 100%) report the same
        # way, as of v0.5.11: "Start charge" until the setpoint readback
        # shows the charge applied, then "Actief". The control action stays
        # a charge for the whole hold, so direct control keeps the charge
        # setpoint on (household loads can't erode the SOC while the cells
        # balance) and the external automation - which only reacts to the
        # change TO "Start charge" (see dashboard/automation_example.yaml) -
        # has already set it by the time the status reads "Actief". Should
        # the setpoint drop away mid-hold, the status falls back to "Start
        # charge" and the automation sets it again. Up to v0.5.10 holding
        # always said "Start charge", whatever the setpoint.
        return ("Actief" if setpoint_w >= charge_engaged_at else "Start charge"), ACTION_CHARGE

    if full.get("active") and full.get("phase") == "scheduled":
        # A full charge that's only scheduled no longer holds the other
        # plans back (as of 2026.10.33): a low charge, a negative price
        # charge or a spike plan whose window is now goes ahead (the low
        # charge plan already counts the full charge's quarters, see
        # with_full_charge); with nothing else going on it's "Full charge
        # scheduled". Up to then this returned right away - for a slow
        # charger whose full charge is spread over days, the low charge plan
        # was off all that time.
        status, action = _compute_system_status_raw(
            setpoint_w, idle_setpoint_w, cur_unit, {"active": False, "phase": None}, neg, spike, low, high,
            battery_now_kwh, low_threshold_kwh, charge_speed_kw, discharge_speed_kw, all_price,
            sent_w=sent_w,
        )
        if status == "Standby":
            return "Full charge scheduled", ACTION_IDLE
        return status, action

    if neg.get("active") and cur_unit < neg.get("charge_end_unit", -1):
        if neg["charge_start_unit"] <= cur_unit < neg["charge_end_unit"]:
            return (
                "Negative price charge" if setpoint_w >= charge_engaged_at else "Start negative price charge"
            ), ACTION_NEGATIVE_PRICE_CHARGE
        if neg["discharge_start_unit"] <= cur_unit < neg["discharge_end_unit"]:
            return ("Actief" if setpoint_w <= -discharge_engaged_at else "Start discharge"), ACTION_DISCHARGE
        if neg["solar_export_start_unit"] <= cur_unit < neg["solar_export_end_unit"]:
            # (as of 2026.10.41 steered: the battery kept out of it, room for the negative window)
            return "Solar export", ACTION_SOLAR_EXPORT
        return "Standby", ACTION_IDLE

    if spike.get("active"):
        if spike["charge_start_unit"] <= cur_unit < spike["charge_end_unit"]:
            return ("Actief" if setpoint_w >= charge_engaged_at else "Start charge"), ACTION_CHARGE
        if cur_unit in (spike.get("grid_units") or ()):
            # (as of 2026.12.2) the rest of the spike's charge window
            return "House from grid", ACTION_GRID_USE
        if spike["discharge_start_unit"] <= cur_unit < spike["discharge_end_unit"]:
            return (
                "Spike discharge" if setpoint_w <= -discharge_engaged_at else "Start spike discharge"
            ), ACTION_SPIKE_DISCHARGE
        # The spike plan stays "active" for its whole lifecycle, charge
        # phase through discharge phase (compute_spike_plan only clears it
        # once cur_unit reaches discharge_end_unit) - so once its own charge
        # window has passed (or, as here, was a zero-length/zero-kWh no-op
        # window) and its discharge window hasn't started yet, this must NOT
        # return "Standby" outright: that would mask a genuinely due low
        # charge plan sitting in that same gap, which is exactly this bug
        # class already fixed in display.charge_display (v0.1.30) and the
        # dashboard charts (v0.1.31) - just never carried over to this
        # function until now. Falling through (no return here) lets the low
        # charge plan below get its turn instead.

    # the house from the grid at low prices (as of 2026.10.41) - outside a
    # charge or sale window
    in_low = low.get("active") and low.get("start_unit", -1) <= cur_unit < low.get("end_unit", -1)
    in_high = high.get("active") and high.get("start_unit", -1) <= cur_unit < high.get("end_unit", -1)
    if not in_low and not in_high and grid_use_now(low, cur_unit):
        return "House from grid", ACTION_GRID_USE

    if low.get("active") and (not high.get("active") or low.get("breach_unit", 999999) <= high.get("breach_unit", 999999)):
        if low["start_unit"] <= cur_unit < low["end_unit"]:
            # Live-target early stop: the window itself is sized in whole
            # 15-minute units at full charge rate, so a small target_kwh can
            # genuinely be delivered before the unit's 15 minutes are up -
            # target_reached (compute_low_charge_plan) latches the moment
            # battery_now_kwh crosses target_energy_kwh, stopping here
            # rather than riding out the rest of the window at full rate.
            if low.get("target_reached"):
                return "Stop", ACTION_IDLE
            return ("Actief" if setpoint_w >= charge_engaged_at else "Start charge"), ACTION_CHARGE
        if cur_unit >= low["end_unit"] and not is_idle:
            return "Stop", ACTION_IDLE
        # (up to 2026.10.41 "Grid usage" here: a label for a battery within
        # 1 kWh of the low threshold waiting for a planned charge - gone now
        # that the house from the grid at low prices is planned, see
        # grid_use_now)
        return "Standby", ACTION_IDLE

    if high.get("active"):
        if high["start_unit"] <= cur_unit < high["end_unit"]:
            # Same live-target early stop as the low charge plan above,
            # mirrored for discharge - see compute_high_discharge_plan.
            if high.get("target_reached"):
                return "Stop", ACTION_IDLE
            return ("Actief" if setpoint_w <= -discharge_engaged_at else "Start discharge"), ACTION_DISCHARGE
        if cur_unit >= high["end_unit"] and not is_idle:
            return "Stop", ACTION_IDLE
        return "Standby", ACTION_IDLE

    return ("Stop" if not is_idle else "Standby"), ACTION_IDLE
