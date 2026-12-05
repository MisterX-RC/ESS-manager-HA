"""Small pure-function helpers that flatten the plan dicts into the
human-readable display values the original sensor exposed as its own
attributes (`charge energy kwh`, `charge start time`, ...). Kept separate
from plans.py because these are presentation-only, not planning logic.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from . import units


def _format_time(now: datetime, cur_unit: int, target_unit: int) -> str:
    """`now` is the coordinator's actual wall-clock timestamp at the moment
    it last recalculated (e.g. 19:23:07), not the start of the current
    15-minute price unit (19:15) - so it's floored to that unit's start
    first. Otherwise every displayed time would carry forward whatever
    odd number of minutes "now" happened to be past the last quarter-hour
    (offset_units * 15 is always a whole multiple of 15, so that leftover
    never cancels out), showing e.g. "19:08" instead of "19:00"/"19:15" and
    drifting a little between updates as the real clock advances.
    """
    # real time, also across a summer-time change (as of 2026.10.25)
    return units.unit_start(now, cur_unit, target_unit).strftime("%a %H:%M")


def _other_charge_first(full: dict, neg: dict, spike: dict, low: dict, cur_unit: int) -> bool:
    """A scheduled full charge no longer holds the other plans back (as of
    2026.10.33): the charge shown is the one that comes first - another
    plan's when it's running now or starts before the full charge's next
    block. A charging full charge always comes first."""
    if full.get("phase") != "scheduled":
        return False
    starts = []
    if neg.get("active") and cur_unit < neg.get("charge_end_unit", -1):
        starts.append(neg.get("charge_start_unit", 0))
    if spike.get("active") and cur_unit < spike.get("charge_end_unit", -1) and spike.get("charge_needed_kwh", 0) > 0:
        starts.append(spike.get("charge_start_unit", 0))
    if low.get("active"):
        starts.append(low.get("start_unit", 0))
    return bool(starts) and min(starts) < full.get("start_unit", 0)


def charge_display(
    full: dict, neg: dict, spike: dict, low: dict, cur_unit: int, now: datetime
) -> tuple[Optional[float], Optional[str], Optional[str]]:
    """Returns (energy_kwh, start_time_text, stop_time_text) for whichever
    plan currently governs the charge side, priority: full charge plan ->
    negative price plan -> spike plan -> low charge plan. All three None
    when nothing's active.

    Full charge plan takes top priority (over the day-to-day cost-driven
    plans) because it's a deliberate, infrequent maintenance action (once
    every `full_charge_interval_days`) rather than routine charging - if
    it's scheduled or actively running, that's the charge cycle worth
    surfacing. Only its "scheduled" and "charging" phases carry a
    start_unit/end_unit/target_kwh to show; "holding" (post-full balancing)
    doesn't represent a charge window at all, so it falls through to the
    other plans same as when full charge plan isn't active.
    """
    if full.get("active") and full.get("phase") in ("scheduled", "charging") and not _other_charge_first(
        full, neg, spike, low, cur_unit
    ):
        return (
            # with blocks (as of 2026.10.6): what this block charges
            round(full.get("block_kwh", full["target_kwh"]), 2),
            _format_time(now, cur_unit, full["start_unit"]),
            _format_time(now, cur_unit, full["end_unit"]),
        )
    if neg.get("active") and cur_unit < neg.get("charge_end_unit", -1):
        return (
            round(neg["achievable_charge_kwh"], 2),
            _format_time(now, cur_unit, neg["charge_start_unit"]),
            _format_time(now, cur_unit, neg["charge_end_unit"]),
        )
    # The spike plan stays "active" for its whole lifetime, charge phase
    # through discharge phase (compute_spike_plan only clears it once
    # cur_unit reaches discharge_end_unit), so this checks the plan's own
    # charge_end_unit here - not discharge_end_unit - otherwise the charge
    # window would still display as upcoming (with a stale, already-past
    # start/stop time) for the entire gap between the charge window ending
    # and the discharge window beginning.
    if spike.get("active") and cur_unit < spike.get("charge_end_unit", -1):
        return (
            round(spike["charge_needed_kwh"], 2),
            _format_time(now, cur_unit, spike["charge_start_unit"]),
            _format_time(now, cur_unit, spike["charge_end_unit"]),
        )
    if low.get("active"):
        return (
            round(low.get("block_kwh", low["target_kwh"]), 2),
            _format_time(now, cur_unit, low["start_unit"]),
            _format_time(now, cur_unit, low["end_unit"]),
        )
    return None, None, None


def discharge_display(
    neg: dict, spike: dict, high: dict, cur_unit: int, now: datetime
) -> tuple[Optional[float], Optional[str], Optional[str]]:
    """Same as charge_display, for the discharge side: negative price plan
    (pre-discharge) -> spike plan -> high discharge plan.
    """
    if neg.get("active") and cur_unit < neg.get("discharge_end_unit", -1) and neg.get("discharge_needed_kwh", 0) > 0:
        return (
            round(neg["discharge_needed_kwh"], 2),
            _format_time(now, cur_unit, neg["discharge_start_unit"]),
            _format_time(now, cur_unit, neg["discharge_end_unit"]),
        )
    if spike.get("active") and cur_unit < spike.get("discharge_end_unit", -1) and spike.get("discharge_target_kwh", 0) > 0:
        return (
            round(spike["discharge_target_kwh"], 2),
            _format_time(now, cur_unit, spike["discharge_start_unit"]),
            _format_time(now, cur_unit, spike["discharge_end_unit"]),
        )
    if high.get("active"):
        return (
            # with blocks (as of 2026.10.10) the first block's own amount
            round(high.get("block_kwh", high["target_kwh"]), 2),
            _format_time(now, cur_unit, high["start_unit"]),
            _format_time(now, cur_unit, high["end_unit"]),
        )
    return None, None, None


def spike_status_text(spike: dict) -> str:
    if spike.get("active"):
        # (as of 2026.12.4) a plan without a sale only charges
        if not (spike.get("discharge_target_kwh") or 0) > 0:
            return f"Charge only (€{spike['day_min_price']} → €{spike['day_max_price']})"
        return f"Active (€{spike['day_min_price']} → €{spike['day_max_price']})"
    return "Inactive"


def negative_price_status_text(neg: dict) -> str:
    if neg.get("active"):
        return f"Active (below €{neg['threshold']}, {neg['achievable_charge_kwh']} kWh)"
    return "Inactive"


def next_full_charge_in_days(interval_days: float, time_since_days: float) -> float:
    return round(max(interval_days - time_since_days, 0), 1)


def cell_voltage_differential_mv(low_v: Optional[float], high_v: Optional[float]) -> Optional[float]:
    """The full-charge balancing plan's voltage_diff input, derived from a
    pair of lowest/highest individual-cell-voltage sensors instead of a BMS
    that already exposes the differential as its own sensor.

    Individual per-cell voltage sensors are conventionally reported in
    Home Assistant in volts (e.g. 3.285), while
    plans.compute_full_charge_plan's balance_threshold default (10.0) - and
    the single-sensor CONF_VOLTAGE_DIFF_ENTITY path - both assume
    millivolts (matching how a BMS like a JK BMS exposes its own "cell
    voltage differential" sensor). So this multiplies by 1000 to convert,
    not just subtracts. None if either reading isn't available - the
    caller should NOT substitute a fallback voltage into the subtraction,
    since that would fabricate a specific (and possibly wrong) differential
    rather than honestly reporting "no reading this cycle" and letting
    compute_full_charge_plan's own None-handling (treat as unbalanced,
    matching its 999.0 default) take over.
    """
    if low_v is None or high_v is None:
        return None
    return round((high_v - low_v) * 1000, 1)


# ---------------------------------------------------------------------------
# Status card data (as of v0.5.0) - the Buy and Sell blocks of the
# integration's own status card, one dict per side.
# ---------------------------------------------------------------------------
def _unit_datetime(now: datetime, cur_unit: int, target_unit: int) -> datetime:
    return units.unit_start(now, cur_unit, target_unit)


def _card_side(
    source: str,
    charging: bool,
    start_unit: int,
    end_unit: int,
    energy_kwh: float,
    target_level_kwh: Optional[float],
    rate_kw: float,
    target_reached: bool,
    cur_unit: int,
    now: datetime,
    battery_now_kwh: float,
    capacity_kwh: float,
) -> dict:
    """One block: when, how much, to which level, and - once it has started
    - how much of it is done, measured on the battery level against the
    plan's target level (energy, not time: a plan stops on its target)."""
    energy = max(float(energy_kwh or 0.0), 0.0)
    started = cur_unit >= start_unit
    if target_reached:
        remaining = 0.0
    elif not started or target_level_kwh is None:
        remaining = energy
    elif charging:
        remaining = min(max(target_level_kwh - battery_now_kwh, 0.0), energy)
    else:
        remaining = min(max(battery_now_kwh - target_level_kwh, 0.0), energy)
    target_soc = None
    if target_level_kwh is not None and capacity_kwh:
        target_soc = round(min(max(target_level_kwh / capacity_kwh * 100.0, 0.0), 100.0), 1)
    return {
        "source": source,
        "start": _unit_datetime(now, cur_unit, start_unit).isoformat(),
        "stop": _unit_datetime(now, cur_unit, end_unit).isoformat(),
        "energy_kwh": round(energy, 2),
        "target_level_kwh": round(target_level_kwh, 2) if target_level_kwh is not None else None,
        "target_soc_percent": target_soc,
        "rate_kw": round(max(float(rate_kw or 0.0), 0.0), 3),
        "started": started,
        "target_reached": bool(target_reached) or (started and remaining <= 0.0 and energy > 0),
        "done_kwh": round(energy - remaining, 2),
        "remaining_kwh": round(remaining, 2),
    }


def _add_blocks(side: dict, plan: dict, cur_unit: int, now: datetime) -> None:
    """A charge (as of 2026.10.6) or sale (2026.10.10) in several blocks: the side shows the first
    (or running) one; `blocks` lists the ones after it as {start, stop,
    energy_kwh} and `more_blocks` counts them, for the cards."""
    later = [b for b in (plan.get("blocks") or [])[1:] if b.get("end_unit", 0) > cur_unit]
    if not later:
        return
    side["more_blocks"] = len(later)
    side["blocks"] = [
        {
            "start": _unit_datetime(now, cur_unit, b["start_unit"]).isoformat(),
            "stop": _unit_datetime(now, cur_unit, b["end_unit"]).isoformat(),
            "energy_kwh": round(float(b.get("kwh", 0) or 0), 2),
        }
        for b in later
    ]


def _holding_side(
    full: dict, balance: dict, cur_unit: int, now: datetime, battery_now_kwh: float, capacity_kwh: float
) -> dict:
    """The Buy block during the full charge plan's holding phase."""
    try:
        start = datetime.fromisoformat(full["hold_start"])
    except (KeyError, TypeError, ValueError):
        start = _unit_datetime(now, cur_unit, full.get("hold_start_unit", cur_unit))
    max_hold = balance.get("max_hold_minutes")
    if max_hold:
        stop = start + timedelta(minutes=float(max_hold))
    else:
        stop = _unit_datetime(now, cur_unit, full.get("hold_end_unit", cur_unit + 1))

    def _rounded(value, digits):
        return round(float(value), digits) if value is not None else None

    return {
        "source": "full_charge",
        "phase": "holding",
        "start": start.isoformat(),
        "stop": stop.isoformat(),
        "energy_kwh": 0.0,
        "target_level_kwh": round(capacity_kwh, 2) if capacity_kwh else None,
        "target_soc_percent": 100.0,
        "rate_kw": 0.0,
        "started": True,
        "target_reached": False,
        "done_kwh": 0.0,
        "remaining_kwh": 0.0,
        "voltage_diff_mv": _rounded(balance.get("voltage_diff_mv"), 1),
        "balance_threshold_mv": _rounded(balance.get("balance_threshold_mv"), 1),
        "battery_voltage": _rounded(balance.get("battery_voltage"), 2),
        "target_voltage": _rounded(balance.get("target_voltage"), 2),
    }


def _level_at_unit(
    forecast: Optional[list], battery_now_kwh: float, now: datetime, unit: int
) -> Optional[float]:
    """The forecast battery level (kWh) at the start of price unit `unit`
    (15-minute units from today's midnight; tomorrow's continue past 96),
    interpolated between now (the live level) and the forecast's hourly
    points (entry i = the level at the end of hour i, hour 0 = this one).
    None without a forecast."""
    if not forecast:
        return None
    now_min = units.seconds_since_midnight(now) / 60.0  # real minutes (as of 2026.10.25)
    target = (unit * 15 - now_min) / 60.0  # hours from now
    if target <= 0:
        return battery_now_kwh
    first = 1.0 - (now.minute + now.second / 60.0) / 60.0  # hours from now to the end of hour 0
    points = [(0.0, battery_now_kwh)] + [(first + i, float(v)) for i, v in enumerate(forecast) if v is not None]
    for (ta, va), (tb, vb) in zip(points, points[1:]):
        if target <= tb:
            return va + (vb - va) * (target - ta) / (tb - ta) if tb > ta else vb
    return points[-1][1]


def card_plans(
    full: dict,
    neg: dict,
    spike: dict,
    low: dict,
    high: dict,
    cur_unit: int,
    now: datetime,
    battery_now_kwh: float,
    capacity_kwh: float,
    forecast: Optional[list] = None,
    balance: Optional[dict] = None,
) -> dict:
    """{"buy": side | None, "sell": side | None} - the same plan priority as
    charge_display / discharge_display (full charge -> negative price ->
    spike -> low charge; negative price -> spike -> high discharge), so the
    card shows what the charge/discharge sensors show (except a spike plan
    without a top-up, which leaves the Buy block to the next plan). `source`
    names the plan, for the card's chip and outline.

    The low charge / high discharge plans carry their target level as
    "battery now +/- amount" (target_energy_kwh), which is only right once
    the window starts - their stop condition only uses it then. For a
    window still ahead (as of v0.5.5) the card's target is the expected
    level at its start (from `forecast`, the forecast with the plans in it)
    +/- the amount, so a sale tomorrow evening doesn't show "SOC now minus
    the sale".

    The full charge plan's holding phase (the balancing wait at 100%, as
    of v0.5.11) fills the Buy block too, with phase "holding": start = when
    the hold began, stop = when it times out (max hold), and from `balance`
    (max_hold_minutes, voltage_diff_mv, balance_threshold_mv,
    battery_voltage, target_voltage) the live readings the card shows. The
    hold ends earlier the moment balance is confirmed."""
    common = (cur_unit, now, battery_now_kwh, capacity_kwh)

    def ahead_target(plan: dict, charging: bool) -> Optional[float]:
        target = plan.get("target_energy_kwh")
        if cur_unit < plan.get("start_unit", 0):
            level = _level_at_unit(forecast, battery_now_kwh, now, plan["start_unit"])
            if level is not None:
                amount = plan.get("target_kwh", 0) or 0
                target = level + amount if charging else level - amount
        return target

    buy = None
    if full.get("active") and full.get("phase") == "holding":
        buy = _holding_side(full, balance or {}, *common)
    elif full.get("active") and full.get("phase") in ("scheduled", "charging") and not _other_charge_first(
        full, neg, spike, low, cur_unit
    ):
        # the whole session (as of 2026.10.33): what it buys over its blocks
        # and the level it ends at - a slow charger spreads a full charge
        # over several sessions, so "100%" was only right for the last one
        blocks = full.get("blocks") or []
        session_kwh = full.get("planned_kwh", full.get("block_kwh", full.get("target_kwh", 0)))
        end_level = capacity_kwh
        if blocks and blocks[-1].get("target_level_kwh") is not None:
            end_level = min(float(blocks[-1]["target_level_kwh"]), capacity_kwh) if capacity_kwh else float(blocks[-1]["target_level_kwh"])
        # (no progress measured against it: the end level counts the usage
        # in between, so "level now vs end level" isn't what's been bought -
        # like before, the block shows its amount until the battery is full)
        buy = _card_side(
            "full_charge", True, full["start_unit"], full["end_unit"], session_kwh,
            None, full.get("effective_charge_per_unit", 0) * 4, False, *common,
        )
        if buy["started"]:
            # the time left is this block's (what the card's "left" is worked
            # out from), not the whole session's
            buy["remaining_kwh"] = round(min(float(full.get("block_kwh", session_kwh) or 0), float(session_kwh or 0)), 2)
            buy["done_kwh"] = 0.0
        if end_level is not None:
            buy["target_level_kwh"] = round(end_level, 2)
            buy["target_soc_percent"] = (
                round(min(max(end_level / capacity_kwh * 100.0, 0.0), 100.0), 1) if capacity_kwh else None
            )
        buy["phase"] = full["phase"]
        _add_blocks(buy, full, cur_unit, now)
        # the balancing wait planned after it (as of 2026.11.14)
        if full.get("hold_end_unit") is not None:
            buy["hold_until"] = _unit_datetime(now, cur_unit, int(full["hold_end_unit"])).isoformat()
    elif neg.get("active") and cur_unit < neg.get("charge_end_unit", -1):
        target = (neg.get("level_at_start_kwh") or 0) + (neg.get("achievable_charge_kwh") or 0)
        buy = _card_side(
            "negative_price", True, neg["charge_start_unit"], neg["charge_end_unit"], neg.get("achievable_charge_kwh", 0),
            target, neg.get("effective_charge_per_unit", 0) * 4, False, *common,
        )
    elif spike.get("active") and cur_unit < spike.get("charge_end_unit", -1) and spike.get("charge_needed_kwh", 0) > 0:
        buy = _card_side(
            "spike", True, spike["charge_start_unit"], spike["charge_end_unit"],
            spike.get("charge_battery_kwh", spike.get("charge_needed_kwh", 0)),
            spike.get("charge_target_level_kwh"), spike.get("effective_charge_per_unit", 0) * 4, False, *common,
        )
    elif low.get("active"):
        # with blocks (as of 2026.10.6) the block shows its own amount
        low_block = {**low, "target_kwh": low.get("block_kwh", low.get("target_kwh", 0))}
        buy = _card_side(
            "low_charge", True, low["start_unit"], low["end_unit"], low_block.get("target_kwh", 0),
            ahead_target(low_block, True), low.get("effective_charge_per_unit", 0) * 4, low.get("target_reached", False),
            *common,
        )
        _add_blocks(buy, low, cur_unit, now)

    sell = None
    if neg.get("active") and cur_unit < neg.get("discharge_end_unit", -1) and neg.get("discharge_needed_kwh", 0) > 0:
        sell = _card_side(
            "negative_price", False, neg["discharge_start_unit"], neg["discharge_end_unit"], neg.get("discharge_needed_kwh", 0),
            neg.get("target_after_discharge_kwh"), neg.get("effective_discharge_per_unit", 0) * 4, False, *common,
        )
    elif spike.get("active") and cur_unit < spike.get("discharge_end_unit", -1) and spike.get("discharge_target_kwh", 0) > 0:
        level = spike.get("level_at_peak_kwh", spike.get("charge_target_level_kwh"))
        target = (level - spike.get("discharge_target_kwh", 0)) if level is not None else None
        sell = _card_side(
            "spike", False, spike["discharge_start_unit"], spike["discharge_end_unit"], spike.get("discharge_target_kwh", 0),
            target, spike.get("effective_discharge_per_unit", 0) * 4, False, *common,
        )
    elif high.get("active"):
        # with blocks (as of 2026.10.10) the block shows its own amount
        high_block = {**high, "target_kwh": high.get("block_kwh", high.get("target_kwh", 0))}
        sell = _card_side(
            "high_discharge", False, high["start_unit"], high["end_unit"], high_block.get("target_kwh", 0),
            ahead_target(high_block, False), high.get("effective_discharge_per_unit", 0) * 4,
            high.get("target_reached", False), *common,
        )
        _add_blocks(sell, high, cur_unit, now)
    return {"buy": buy, "sell": sell}


def unit_windows(units: list[int], kwh: dict, cur_unit: int, now) -> list[dict]:
    """Quarters as windows for the charts: [{start, stop, kwh}] - runs."""
    units = sorted(u for u in units if u >= cur_unit)
    out: list[list] = []
    for u in units:
        if out and u == out[-1][1]:
            out[-1][1] = u + 1
            out[-1][2] += kwh.get(u, 0.0)
        else:
            out.append([u, u + 1, kwh.get(u, 0.0)])
    return [
        {"start": _unit_datetime(now, cur_unit, a).isoformat(), "stop": _unit_datetime(now, cur_unit, b).isoformat(),
         "kwh": round(k, 2)}
        for a, b, k in out
    ]


def sun_over(solar: Optional[list], hour0_unit: int, a: int, b: int) -> Optional[bool]:
    """Whether the sun is forecast in quarters a..b (as of 2026.12.8): any of
    their hours with at least SUN_MIN_KWH; None without a solar forecast."""
    if solar is None:
        return None
    first, last = max((a - hour0_unit) // 4, 0), max((b - 1 - hour0_unit) // 4, 0)
    return any((solar[h] or 0.0) >= SUN_MIN_KWH for h in range(first, last + 1) if h < len(solar))


SUN_MIN_KWH = 0.02


def grid_use_windows(low: dict, cur_unit: int, now, solar: Optional[list] = None) -> list[dict]:
    """The quarters the house is taken from the grid (as of 2026.10.41), as
    windows for the charts. With `solar` (hourly from this hour, as of
    2026.12.8) each window says whether the sun is forecast in it (`sun`) -
    a window of about 0 kWh without it means little use is forecast."""
    kwh = dict(zip(low.get("grid_units") or [], low.get("grid_unit_kwh") or []))
    windows = unit_windows(list(low.get("grid_units") or []), kwh, cur_unit, now)
    if solar is not None:
        hour0 = cur_unit - (now.minute // 15)
        units = sorted(u for u in (low.get("grid_units") or []) if u >= cur_unit)
        runs: list[list[int]] = []
        for u in units:
            if runs and u == runs[-1][1]:
                runs[-1][1] = u + 1
            else:
                runs.append([u, u + 1])
        for w, (a, b) in zip(windows, runs):
            w["sun"] = sun_over(solar, hour0, a, b)
    return windows

def plan_overview(
    full: dict,
    neg: dict,
    spike: dict,
    low: dict,
    high: dict,
    cur_unit: int,
    now: datetime,
    capacity_kwh: float,
    buy: Optional[list] = None,
    sell: Optional[list] = None,
    solar: Optional[list] = None,
) -> list[dict]:
    """Every plan from now on, in time order (as of 2026.11.19 - the status
    card's planning panel): [{kind, start, stop, kwh, soc, price, ...}].
    Kinds: charge, sell (the low charge / high discharge blocks), grid (the
    house from the grid), full_charge (its blocks; the last with hold_until)
    and balancing (the wait at 100 %), spike_charge / spike_sell,
    negative_charge / negative_sell / solar_export. soc: the battery level
    after it (%), price: the average buy (or, for a sale, sell) price."""
    full, neg, spike, low, high = (x or {} for x in (full, neg, spike, low, high))
    items: list[dict] = []

    def avg(prices, a, b):
        vals = [prices[u] for u in range(max(a, 0), b) if prices and u < len(prices) and prices[u] is not None]
        return round(sum(vals) / len(vals), 4) if vals else None

    def add(kind, a, b, kwh=None, level=None, selling=False, **extra):
        a, b = int(a), int(b)
        if b <= cur_unit or b <= a:
            return
        item = {
            "kind": kind,
            "start": _unit_datetime(now, cur_unit, a).isoformat(),
            "stop": _unit_datetime(now, cur_unit, b).isoformat(),
            "kwh": round(float(kwh), 2) if kwh is not None else None,
            "soc": (round(min(max(level / capacity_kwh * 100.0, 0.0), 100.0)) if level is not None and capacity_kwh else None),
            "price": avg(sell if selling else buy, a, b),
            "running": a <= cur_unit < b,
        }
        item.update(extra)
        items.append(item)

    for b in low.get("blocks") or ([] if not low.get("active") else
                                   [{"start_unit": low["start_unit"], "end_unit": low["end_unit"],
                                     "kwh": low.get("block_kwh", low.get("target_kwh")),
                                     "target_level_kwh": low.get("target_energy_kwh")}]):
        if low.get("active"):
            add("charge", b["start_unit"], b["end_unit"], b.get("kwh"), b.get("target_level_kwh"))
    for b in high.get("blocks") or ([] if not high.get("active") else
                                    [{"start_unit": high["start_unit"], "end_unit": high["end_unit"],
                                      "kwh": high.get("block_kwh", high.get("target_kwh")),
                                      "target_level_kwh": high.get("target_energy_kwh")}]):
        if high.get("active"):
            add("sell", b["start_unit"], b["end_unit"], b.get("kwh"), b.get("target_level_kwh"), selling=True)
    kwh = dict(zip(low.get("grid_units") or [], low.get("grid_unit_kwh") or []))
    units = sorted(u for u in (low.get("grid_units") or []) if u >= cur_unit)
    run: list = []
    for u in units + [None]:
        if run and (u is None or u != run[-1] + 1):
            sun = sun_over(solar, cur_unit - (now.minute // 15), run[0], run[-1] + 1)
            add("grid", run[0], run[-1] + 1, sum(kwh.get(x, 0.0) for x in run), **({"sun": sun} if sun is not None else {}))
            run = []
        if u is not None:
            run.append(u)
    if full.get("active"):
        if full.get("phase") == "holding":
            add("balancing", full.get("hold_start_unit", cur_unit), full.get("hold_end_unit", cur_unit + 1),
                level=capacity_kwh)
        elif full.get("phase") in ("scheduled", "charging"):
            blocks = full.get("blocks") or [{"start_unit": full["start_unit"], "end_unit": full["end_unit"],
                                             "kwh": full.get("block_kwh", full.get("target_kwh"))}]
            for i, b in enumerate(blocks):
                extra = {}
                if i == len(blocks) - 1 and full.get("hold_end_unit") is not None:
                    extra["hold_until"] = _unit_datetime(now, cur_unit, int(full["hold_end_unit"])).isoformat()
                add("full_charge", b["start_unit"], b["end_unit"], b.get("kwh"),
                    min(float(b.get("target_level_kwh") or capacity_kwh), capacity_kwh), **extra)
    if spike.get("active"):
        if spike.get("charge_needed_kwh", 0) > 0:
            add("spike_charge", spike["charge_start_unit"], spike["charge_end_unit"],
                spike.get("charge_battery_kwh", spike.get("charge_needed_kwh")),
                spike.get("charge_target_level_kwh"))
        level = spike.get("level_at_peak_kwh", spike.get("charge_target_level_kwh"))
        if spike.get("discharge_target_kwh", 0) > 0:
            add("spike_sell", spike["discharge_start_unit"], spike["discharge_end_unit"], spike.get("discharge_target_kwh"),
                (level - spike.get("discharge_target_kwh", 0)) if level is not None else None, selling=True)
    if neg.get("active"):
        if neg.get("discharge_needed_kwh", 0) > 0:
            add("negative_sell", neg["discharge_start_unit"], neg["discharge_end_unit"], neg.get("discharge_needed_kwh"),
                neg.get("target_after_discharge_kwh"), selling=True)
        add("negative_charge", neg["charge_start_unit"], neg["charge_end_unit"], neg.get("achievable_charge_kwh"),
            (neg.get("level_at_start_kwh") or 0) + (neg.get("achievable_charge_kwh") or 0))
        if neg.get("solar_export_end_unit", 0) > neg.get("solar_export_start_unit", 0):
            add("solar_export", neg["solar_export_start_unit"], neg["solar_export_end_unit"], selling=True)
    items.sort(key=lambda i: (i["start"], i["stop"]))
    return items
