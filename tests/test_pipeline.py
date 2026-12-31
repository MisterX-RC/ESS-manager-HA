"""Standalone sanity test for the ported pipeline (forecasting.py + plans.py
+ display.py) - no Home Assistant needed, mirrors the original project's
test_120h_pipeline.py / test_partial_hour.py validation approach.

Run with: python3 test_pipeline.py   (from the repo root)
"""
import importlib.util
import os
import sys
import types
from datetime import datetime, timedelta, timezone

# Load the pure-Python modules directly, bypassing custom_components/
# ess_manager/__init__.py (which imports Home Assistant itself and isn't
# available in this standalone test environment).
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_PKG_DIR = os.path.join(_REPO_ROOT, "custom_components", "ess_manager")
_pkg = types.ModuleType("ess_manager_pure")
_pkg.__path__ = [_PKG_DIR]
sys.modules["ess_manager_pure"] = _pkg


def _load(name):
    spec = importlib.util.spec_from_file_location(f"ess_manager_pure.{name}", os.path.join(_PKG_DIR, f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"ess_manager_pure.{name}"] = module
    spec.loader.exec_module(module)
    return module


_load("const")
control = _load("control")
units = _load("units")
forecasting = _load("forecasting")
plans = _load("plans")
display = _load("display")
ev = _load("ev")
usage_forecast = _load("usage_forecast")
transport = _load("transport")
sensor_watch = _load("sensor_watch")
price_incl = _load("price_incl")
savings = _load("savings")
price_reference = _load("price_reference")
price_schedule = _load("price_schedule")
price_forecast = _load("price_forecast")
concept = _load("concept")
price_cache = _load("price_cache")

FAILURES = []


def check(label, condition):
    status = "PASS" if condition else "FAIL"
    if not condition:
        FAILURES.append(label)
    print(f"[{status}] {label}")


# ---------------------------------------------------------------------------
# forecasting.py
# ---------------------------------------------------------------------------
now = datetime(2026, 9, 16, 14, 37, 0)
base_hour = now.replace(minute=0, second=0, microsecond=0)

solar_points = [
    {"period_start": (base_hour + timedelta(hours=h)).isoformat(), "pv_estimate": 1.5}
    for h in range(0, 48)
]
solar = forecasting.build_solar_forecast(solar_points, now, hours=121)
check("solar forecast is 121 long", len(solar) == 121)
check("solar[0] resolved from source data", solar[0] == 1.5)
check("solar[120] is None (no source data that far out)", solar[120] is None)

usage = [1.0] * 121  # a flat 1 kWh/h household usage forecast

net = forecasting.build_net_energy(solar, usage)
check("net energy length matches solar length", len(net) == len(solar))
check("net[0] == solar[0] - usage[0]", net[0] == round(1.5 - 1.0, 3))
check("net[120] treats missing solar as 0", net[120] == round(0 - 1.0, 3))

# Partial-hour compensation: at minute=37, fraction_remaining = 23/60
start_kwh = 15.0
battery_forecast = forecasting.build_battery_forecast(net, start_kwh, now)
fraction_remaining = (60 - now.minute) / 60
expected_h0 = round(start_kwh + net[0] * fraction_remaining, 2)
check("battery_forecast[0] applies partial-hour scaling", battery_forecast[0] == expected_h0)
expected_h1 = round(expected_h0 + net[1], 2)
check("battery_forecast[1] is a full, unscaled hour", battery_forecast[1] == expected_h1)

# minute=0 must exactly reproduce the unscaled (no-op) case
now_top_of_hour = datetime(2026, 9, 16, 14, 0, 0)
battery_forecast_top = forecasting.build_battery_forecast(net, start_kwh, now_top_of_hour)
check(
    "at minute=0, partial-hour scaling is a no-op",
    battery_forecast_top[0] == round(start_kwh + net[0], 2),
)

# build_battery_forecast's optional max_charge_kw/max_discharge_kw - the
# battery's own physical power limit, distinct from the grid-charge-speed
# tunables used by the planning engines. h0: solar surplus of 8 kWh (would
# charge faster than a 5 kW physical limit); h1: usage deficit of 6 kWh
# (would discharge faster than a 3 kW physical limit); h2/h3 stay within
# both limits and should be completely unaffected.
cap_net = [8.0, -6.0, 2.0, -1.0]
cap_start = 10.0
uncapped_cap_forecast = forecasting.build_battery_forecast(cap_net, cap_start, now_top_of_hour)
capped_forecast = forecasting.build_battery_forecast(
    cap_net, cap_start, now_top_of_hour, max_charge_kw=5.0, max_discharge_kw=3.0
)
check(
    "build_battery_forecast without a cap follows the raw solar/usage net exactly",
    uncapped_cap_forecast == [18.0, 12.0, 14.0, 13.0],
)
check(
    "build_battery_forecast's max_charge_kw clamps an hour's charge to the battery's physical limit",
    capped_forecast[0] == round(cap_start + 5.0, 2),
)
check(
    "build_battery_forecast's max_discharge_kw clamps an hour's discharge to the battery's physical limit",
    capped_forecast[1] == round(capped_forecast[0] - 3.0, 2),
)
check(
    "build_battery_forecast's caps don't affect hours already within both limits",
    capped_forecast[2] == round(capped_forecast[1] + 2.0, 2) and capped_forecast[3] == round(capped_forecast[2] - 1.0, 2),
)

# The cap applies to the full-hour-equivalent rate before the partial-hour
# scaling, not after - at minute=37 (fraction_remaining = 23/60), the
# clamped-to-5kW h0 should scale by that fraction, not the raw 8kW.
now_partial = datetime(2026, 9, 16, 14, 37, 0)
capped_partial = forecasting.build_battery_forecast(
    cap_net, cap_start, now_partial, max_charge_kw=5.0, max_discharge_kw=3.0
)
partial_fraction = (60 - 37) / 60
check(
    "build_battery_forecast applies the charge/discharge cap before partial-hour scaling, not after",
    capped_partial[0] == round(cap_start + 5.0 * partial_fraction, 2),
)

# ---------------------------------------------------------------------------
# plans.py - low charge plan / high discharge plan basic breach detection
# ---------------------------------------------------------------------------
# Build a synthetic forecast that dips below the low threshold at hour 5,
# and a flat price curve so the cheapest-window search is well-defined.
synthetic_forecast = [10.0] * 5 + [2.0] * 20  # breaches low_threshold=3.0 at h=5
all_price = [0.30] * 40 + [0.10] * 20 + [0.30] * 40  # cheap window units 40-59
usage_flat = [1.0] * 121

low_plan = plans.compute_low_charge_plan(
    None,
    cur_unit=0,
    forecast_with_spike=synthetic_forecast,
    now=now_top_of_hour,
    charge_speed_kw=7.0,
    low_threshold_kwh=3.0,
    minimum_charge_target_kwh=5.0,
    upper_limit_kwh=30.0,
    usage=usage_flat,
    all_price=all_price,
    planning_horizon_hours=72,
    battery_now_kwh=10.0,
)
check("low charge plan detects the breach", low_plan["active"] is True)
# breach_offset_units = units_to_next_hour (4, since now is exactly on the
# hour) + hour_index * 4 = 4 + 5*4 = 24 - ported verbatim from the original
# template sensor's `low charge plan` attribute.
check("low charge plan's breach_unit accounts for the current-hour offset", low_plan["breach_unit"] == 24)

# A forecast that never breaches should report inactive
no_breach_forecast = [10.0] * 25
low_plan_inactive = plans.compute_low_charge_plan(
    None,
    cur_unit=0,
    forecast_with_spike=no_breach_forecast,
    now=now_top_of_hour,
    charge_speed_kw=7.0,
    low_threshold_kwh=3.0,
    minimum_charge_target_kwh=5.0,
    upper_limit_kwh=30.0,
    usage=usage_flat,
    all_price=all_price,
    planning_horizon_hours=72,
    battery_now_kwh=10.0,
)
check("low charge plan reports inactive with no breach", low_plan_inactive["active"] is False)

high_breach_forecast = [10.0] * 5 + [40.0] * 20  # breaches high_threshold=33 at h=5
high_plan = plans.compute_high_discharge_plan(
    None,
    cur_unit=0,
    forecast_with_spike=high_breach_forecast,
    now=now_top_of_hour,
    discharge_speed_kw=10.0,
    high_threshold_kwh=33.0,
    low_threshold_kwh=3.0,
    usage=usage_flat,
    all_price=all_price,
    planning_horizon_hours=72,
    battery_now_kwh=10.0,
)
check("high discharge plan detects the breach", high_plan["active"] is True)

# Lock-in: once active and cur_unit is inside [start_unit, end_unit), the
# exact same dict must be returned unchanged, not recomputed.
locked_again = plans.compute_low_charge_plan(
    low_plan,
    cur_unit=low_plan["start_unit"],
    forecast_with_spike=[999.0] * 25,  # deliberately different input data
    now=now_top_of_hour,
    charge_speed_kw=7.0,
    low_threshold_kwh=3.0,
    minimum_charge_target_kwh=5.0,
    upper_limit_kwh=30.0,
    usage=usage_flat,
    all_price=all_price,
    planning_horizon_hours=72,
    battery_now_kwh=10.0,  # unchanged from low_plan's own reading, well under its target_energy_kwh (30.0) - target_reached must stay False so this stays a pure echo
)
check("an active plan locks in and ignores new input mid-window", locked_again == low_plan)

# Live report (v0.2.3): the forecast first dips under the 3.0 kWh threshold
# at hour 14 (2.89) but keeps falling to -0.38 at hour 19 before solar
# recovers it at hour 23. The plan used to size the charge against the
# first-crossing hour only (a 0.11 kWh "charge"); it must cover the lowest
# point of the dip (3.0 - -0.38 = 3.38 kWh), with the deadline still at the
# first crossing.
live_dip_forecast = [7.81, 9.11, 9.93, 10.61, 10.74, 9.83, 8.67, 7.14, 6.13, 5.56, 5.01, 4.45, 3.91, 3.4,
                     2.89, 2.37, 1.85, 1.33, 0.66, -0.38, -0.18, 0.55, 1.91, 4.44, 7.09, 10.01]
live_dip_plan = plans.compute_low_charge_plan(
    None,
    cur_unit=48,
    forecast_with_spike=live_dip_forecast,
    now=now_top_of_hour,
    charge_speed_kw=10.0,
    low_threshold_kwh=3.0,
    minimum_charge_target_kwh=3.0,
    upper_limit_kwh=10.74,  # no headroom term, so the dip alone decides target_kwh
    usage=usage_flat,
    all_price=[0.20] * 192,
    planning_horizon_hours=72,
    battery_now_kwh=7.38,
)
check(
    "low charge plan sizes the charge against the dip's lowest point, not the first hour it crosses the threshold",
    live_dip_plan["dip_min_kwh"] == -0.38 and live_dip_plan["deficit_kwh"] == 3.38 and live_dip_plan["target_kwh"] == 3.38,
)
check(
    "low charge plan's deadline (breach_unit) is still the dip's first crossing",
    live_dip_plan["breach_unit"] == 48 + 4 + 14 * 4,
)
# A separate, later dip (after the forecast climbs back above the threshold)
# must NOT inflate this plan - it gets its own plan once this one is behind us.
two_dip_forecast = [8.0] * 3 + [2.5, 2.0, 2.5] + [8.0] * 5 + [-5.0] + [8.0] * 5
two_dip_plan = plans.compute_low_charge_plan(
    None,
    cur_unit=0,
    forecast_with_spike=two_dip_forecast,
    now=now_top_of_hour,
    charge_speed_kw=10.0,
    low_threshold_kwh=3.0,
    minimum_charge_target_kwh=3.0,
    upper_limit_kwh=8.0,
    usage=usage_flat,
    all_price=[0.20] * 192,
    planning_horizon_hours=72,
    battery_now_kwh=8.0,
)
check(
    "low charge plan only sizes against the first dip, not a separate later one",
    two_dip_plan["dip_min_kwh"] == 2.0 and two_dip_plan["deficit_kwh"] == 1.0,
)

# ---------------------------------------------------------------------------
# plans.py - live-target early stop (target_energy_kwh / target_reached)
# ---------------------------------------------------------------------------
# low_plan's own target_energy_kwh is 30.0 (battery_now_kwh=10.0 + target_kwh=20.0,
# see the comment on its battery_now_kwh= above). Feeding that reading back in
# while still inside the window must latch target_reached, still echoing every
# other field from prev unchanged.
low_plan_target_reached = plans.compute_low_charge_plan(
    low_plan,
    cur_unit=low_plan["start_unit"],
    forecast_with_spike=[999.0] * 25,  # deliberately different input data - must be ignored
    now=now_top_of_hour,
    charge_speed_kw=7.0,
    low_threshold_kwh=3.0,
    minimum_charge_target_kwh=5.0,
    upper_limit_kwh=30.0,
    usage=usage_flat,
    all_price=all_price,
    planning_horizon_hours=72,
    battery_now_kwh=low_plan["target_energy_kwh"],
)
check(
    "compute_low_charge_plan latches target_reached once battery_now_kwh reaches target_energy_kwh mid-window",
    low_plan_target_reached == {**low_plan, "target_reached": True},
)

# Once latched, a later cycle reporting a lower battery_now_kwh (e.g. a
# setpoint-readback dip right after stopping) must NOT unlatch it - the plan
# keeps echoing target_reached=True for the rest of the window.
low_plan_stays_latched = plans.compute_low_charge_plan(
    low_plan_target_reached,
    cur_unit=low_plan["start_unit"],
    forecast_with_spike=[999.0] * 25,
    now=now_top_of_hour,
    charge_speed_kw=7.0,
    low_threshold_kwh=3.0,
    minimum_charge_target_kwh=5.0,
    upper_limit_kwh=30.0,
    usage=usage_flat,
    all_price=all_price,
    planning_horizon_hours=72,
    battery_now_kwh=low_plan["target_energy_kwh"] - 5.0,  # dipped back below target
)
check(
    "compute_low_charge_plan's target_reached latch survives a later reading dropping back below target_energy_kwh",
    low_plan_stays_latched == low_plan_target_reached,
)

# Mirror both cases for compute_high_discharge_plan (high_plan's own
# target_energy_kwh is 3.0: battery_now_kwh=10.0 - surplus=7.0).
high_plan_target_reached = plans.compute_high_discharge_plan(
    high_plan,
    cur_unit=high_plan["start_unit"],
    forecast_with_spike=[999.0] * 25,
    now=now_top_of_hour,
    discharge_speed_kw=10.0,
    high_threshold_kwh=33.0,
    low_threshold_kwh=3.0,
    usage=usage_flat,
    all_price=all_price,
    planning_horizon_hours=72,
    battery_now_kwh=high_plan["target_energy_kwh"],
)
check(
    "compute_high_discharge_plan latches target_reached once battery_now_kwh drops to target_energy_kwh mid-window",
    high_plan_target_reached == {**high_plan, "target_reached": True},
)

high_plan_stays_latched = plans.compute_high_discharge_plan(
    high_plan_target_reached,
    cur_unit=high_plan["start_unit"],
    forecast_with_spike=[999.0] * 25,
    now=now_top_of_hour,
    discharge_speed_kw=10.0,
    high_threshold_kwh=33.0,
    low_threshold_kwh=3.0,
    usage=usage_flat,
    all_price=all_price,
    planning_horizon_hours=72,
    battery_now_kwh=high_plan["target_energy_kwh"] + 5.0,  # bounced back above target
)
check(
    "compute_high_discharge_plan's target_reached latch survives a later reading rising back above target_energy_kwh",
    high_plan_stays_latched == high_plan_target_reached,
)

# compute_system_status must report "Stop" the moment target_reached is set,
# instead of riding out the rest of the window as "Actief"/"Start charge" (or
# the discharge equivalents) - this is the whole point of the second trigger.
status_low_target_reached = plans.compute_system_status(
    setpoint_w=4000.0,
    idle_setpoint_w=0.0,
    cur_unit=21,
    full={"active": False, "phase": None},
    neg={"active": False},
    spike={"active": False},
    low={"active": True, "start_unit": 20, "end_unit": 24, "breach_unit": 30, "target_reached": True},
    high={"active": False, "breach_unit": 999999},
    battery_now_kwh=10.0,
    low_threshold_kwh=3.0,
    charge_speed_kw=7.0,
    discharge_speed_kw=10.0,
    all_price=[0.20] * 96,
)
check(
    "system_status reports Stop for a low charge plan once target_reached, even mid-window with the setpoint still engaged",
    status_low_target_reached == "Stop",
)

status_high_target_reached = plans.compute_system_status(
    setpoint_w=-8000.0,
    idle_setpoint_w=0.0,
    cur_unit=21,
    full={"active": False, "phase": None},
    neg={"active": False},
    spike={"active": False},
    low={"active": False, "breach_unit": 999999},
    high={"active": True, "start_unit": 20, "end_unit": 24, "breach_unit": 30, "target_reached": True},
    battery_now_kwh=10.0,
    low_threshold_kwh=3.0,
    charge_speed_kw=7.0,
    discharge_speed_kw=10.0,
    all_price=[0.20] * 96,
)
check(
    "system_status reports Stop for a high discharge plan once target_reached, even mid-window with the setpoint still engaged",
    status_high_target_reached == "Stop",
)

# ---------------------------------------------------------------------------
# plans.py - negative price plan + spike plan + composition chain smoke test
# ---------------------------------------------------------------------------
neg_price = [0.10] * 40 + [-0.30] * 8 + [0.10] * 40  # negative window units 40-47
neg_plan = plans.compute_negative_price_plan(
    None,
    cur_unit=0,
    now=now_top_of_hour,
    all_price=neg_price,
    threshold=-0.20,
    battery_forecast=[10.0] * 30,
    discharge_speed_kw=10.0,
    negative_price_charge_speed_kw=15.0,
    low_threshold_kwh=3.0,
    high_threshold_kwh=33.0,
)
check("negative price plan detects the negative window", neg_plan["active"] is True)
check("negative price plan's charge window starts at unit 40", neg_plan["charge_start_unit"] == 40)

composed_neg = plans.compose_forecast_with_negative_price(
    [10.0] * 30, neg_plan, cur_unit=0, now=now_top_of_hour, cap=33.0 - 0.01
)
check("composed-with-negative-price forecast is same length", len(composed_neg) == 30)

spike_price = [0.10] * 30 + [0.60] * 4 + [0.10] * 62  # a clear spike around units 30-33
spike_plan = plans.compute_spike_plan(
    None,
    cur_unit=0,
    all_price=spike_price,
    battery_forecast=[10.0] * 30,
    usage=usage_flat,
    low_threshold_kwh=3.0,
    upper_limit_kwh=30.0,
    high_threshold_kwh=33.0,
    spike_margin=0.40,
    charge_speed_kw=7.0,
    spike_discharge_speed_kw=15.0,
    neg_plan={"active": False},
    minimum_charge_target_kwh=5.0,
)
check("spike plan detects the qualifying spread", spike_plan["active"] is True)

# ---------------------------------------------------------------------------
# compute_spike_plan - a forecasted top-up smaller than minimum_charge_target_kwh
# is treated as "close enough to full" and not scheduled at all, same threshold
# the low charge plan uses to avoid trivial charges - added per Timo, who caught
# a live 1.16 kWh top-up (well under a 5.0 kWh minimum) showing up as a real
# "Start charge" trigger just to counteract a small forecasted pre-peak dip.
# ---------------------------------------------------------------------------
tiny_gap_forecast = [29.5] * 30  # only 0.5 kWh under upper_limit_kwh (30.0)
spike_plan_below_minimum = plans.compute_spike_plan(
    None,
    cur_unit=0,
    all_price=spike_price,
    battery_forecast=tiny_gap_forecast,
    usage=usage_flat,
    low_threshold_kwh=3.0,
    upper_limit_kwh=30.0,
    high_threshold_kwh=33.0,
    spike_margin=0.40,
    charge_speed_kw=7.0,
    spike_discharge_speed_kw=15.0,
    neg_plan={"active": False},
    minimum_charge_target_kwh=5.0,
)
check(
    "spike plan skips a sub-minimum top-up entirely (charge_needed_kwh forced to 0, zero-length window)",
    spike_plan_below_minimum["charge_needed_kwh"] == 0
    and spike_plan_below_minimum["charge_start_unit"] == spike_plan_below_minimum["charge_end_unit"],
)

spike_plan_above_minimum = plans.compute_spike_plan(
    None,
    cur_unit=0,
    all_price=spike_price,
    battery_forecast=[24.5] * 30,  # 5.5 kWh under upper_limit_kwh - just above the 5.0 minimum
    usage=usage_flat,
    low_threshold_kwh=3.0,
    upper_limit_kwh=30.0,
    high_threshold_kwh=33.0,
    spike_margin=0.40,
    charge_speed_kw=7.0,
    spike_discharge_speed_kw=15.0,
    neg_plan={"active": False},
    minimum_charge_target_kwh=5.0,
)
check(
    "spike plan still schedules a genuine top-up once it clears the minimum",
    spike_plan_above_minimum["charge_needed_kwh"] == 5.5
    and spike_plan_above_minimum["charge_start_unit"] < spike_plan_above_minimum["charge_end_unit"],
)

composed_spike = plans.compose_forecast_with_spike(
    composed_neg, spike_plan, cur_unit=0, now=now_top_of_hour, cap=33.0 - 0.01
)
check("composed-with-spike forecast is same length", len(composed_spike) == 30)

adjusted = plans.compose_forecast_adjusted(
    composed_spike, {"active": False}, {"active": False}, cur_unit=0, now=now_top_of_hour
)
check(
    "forecast_adjusted with no active low/high plan equals its base input",
    adjusted == [round(v, 2) for v in composed_spike],
)

# compose_forecast_adjusted must use the plan's own target_kwh, not its
# effective_discharge_per_unit/effective_charge_per_unit rate - a live report
# showed a genuine 0.09 kWh discharge target (against a much larger
# effective_discharge_per_unit, since units_needed always rounds up to at
# least one whole 15-minute unit) rendering as a ~2.72 kWh drop on the SOC
# forecast/chart - an apparent undershoot that never actually happens once
# the live target-energy stop (commit 39) halts the real discharge at 0.09
# kWh. A tiny target_kwh over a whole-unit window must show up as only that
# tiny amount, not the full per-unit rate times the window length.
adjusted_undersized_discharge = plans.compose_forecast_adjusted(
    [10.0] * 4,
    {"active": False},
    {
        "active": True,
        "start_unit": 0,
        "end_unit": 1,
        "target_kwh": 0.09,
        "effective_discharge_per_unit": 2.7183,
    },
    cur_unit=0,
    now=now_top_of_hour,
)
check(
    "forecast_adjusted charts an undersized discharge plan's real target_kwh, not its whole-unit effective rate (no phantom overshoot/undershoot)",
    adjusted_undersized_discharge == [9.91, 9.91, 9.91, 9.91],
)

adjusted_undersized_charge = plans.compose_forecast_adjusted(
    [10.0] * 4,
    {
        "active": True,
        "start_unit": 0,
        "end_unit": 1,
        "target_kwh": 0.12,
        "effective_charge_per_unit": 1.75,
    },
    {"active": False},
    cur_unit=0,
    now=now_top_of_hour,
)
check(
    "forecast_adjusted mirrors the same fix for an undersized low charge plan",
    adjusted_undersized_charge == [10.12, 10.12, 10.12, 10.12],
)

# The full-charge plan's "scheduled"/"charging" phases add energy the same
# way the low charge plan does (v0.1.14) - a per-unit rate over its own
# start_unit/end_unit, unaffected by whether low/high are active.
adjusted_full_charging = plans.compose_forecast_adjusted(
    [10.0] * 4,
    {"active": False},
    {"active": False},
    cur_unit=0,
    now=now_top_of_hour,
    full={"active": True, "phase": "charging", "start_unit": 0, "end_unit": 8, "effective_charge_per_unit": 0.5},
    upper_limit_kwh=15.0,
)
check(
    "forecast_adjusted adds the full-charge plan's charging delta over its own window, then holds it",
    adjusted_full_charging == [12.0, 14.0, 14.0, 14.0],
)

# The full-charge plan's "holding" phase pins the forecast at 100%
# (upper_limit_kwh) across hold_start_unit..hold_end_unit instead of
# adding a delta - the system genuinely sits at the ceiling during that
# wait rather than declining per the usage forecast.
adjusted_full_holding = plans.compose_forecast_adjusted(
    [14.0, 13.5, 13.0, 12.5],
    {"active": False},
    {"active": False},
    cur_unit=0,
    now=now_top_of_hour,
    full={"active": True, "phase": "holding", "hold_start_unit": 0, "hold_end_unit": 8},
    upper_limit_kwh=15.0,
)
check(
    "forecast_adjusted pins the battery forecast at upper_limit_kwh across the full-charge plan's holding window",
    adjusted_full_holding == [15.0, 15.0, 13.0, 12.5],
)

# ---------------------------------------------------------------------------
# system_status
# ---------------------------------------------------------------------------
status_idle = plans.compute_system_status(
    setpoint_w=0.0,
    idle_setpoint_w=0.0,
    cur_unit=10,
    full={"active": False, "phase": None},
    neg={"active": False},
    spike={"active": False},
    low={"active": False, "breach_unit": 999999},
    high={"active": False, "breach_unit": 999999},
    battery_now_kwh=15.0,
    low_threshold_kwh=3.0,
    charge_speed_kw=7.0,
    discharge_speed_kw=10.0,
    all_price=[0.20] * 96,
)
check("system_status is Standby when everything is idle and inactive", status_idle == "Standby")

status_charging = plans.compute_system_status(
    setpoint_w=0.0,
    idle_setpoint_w=0.0,
    cur_unit=20,
    full={"active": False, "phase": None},
    neg={"active": False},
    spike={"active": False},
    low={"active": True, "start_unit": 20, "end_unit": 24, "breach_unit": 30},
    high={"active": False, "breach_unit": 999999},
    battery_now_kwh=2.0,
    low_threshold_kwh=3.0,
    charge_speed_kw=7.0,
    discharge_speed_kw=10.0,
    all_price=[0.20] * 96,
)
check("system_status is Start charge when low plan's window just opened", status_charging == "Start charge")

status_full_scheduled = plans.compute_system_status(
    setpoint_w=0.0,
    idle_setpoint_w=0.0,
    cur_unit=93,
    full={"active": True, "phase": "scheduled", "start_unit": 135, "end_unit": 164, "target_kwh": 11.99},
    neg={"active": False},
    spike={"active": False},
    low={"active": False, "breach_unit": 999999},
    high={"active": False, "breach_unit": 999999},
    battery_now_kwh=3.15,
    low_threshold_kwh=1.5,
    charge_speed_kw=7.0,
    discharge_speed_kw=10.0,
    all_price=[0.20] * 192,
)
check(
    "system_status shows Full charge scheduled instead of falling through to Standby",
    status_full_scheduled == "Full charge scheduled",
)

status_awaiting_solar = plans.compute_system_status(
    setpoint_w=0.0,
    idle_setpoint_w=0.0,
    cur_unit=81,
    full={"active": False, "phase": None, "relying_on_peak_unit": 540},
    neg={"active": False},
    spike={"active": False},
    low={"active": False, "breach_unit": 999999},
    high={"active": False, "breach_unit": 999999, "suppressed_by_full_charge": True},
    battery_now_kwh=9.5,
    low_threshold_kwh=1.5,
    charge_speed_kw=7.0,
    discharge_speed_kw=10.0,
    all_price=[0.20] * 192,
)
check(
    "system_status shows Awaiting solar (full charge) instead of a bare Standby when relying on a future peak",
    status_awaiting_solar == "Awaiting solar (full charge)",
)

status_awaiting_solar_overridden_by_real_action = plans.compute_system_status(
    setpoint_w=4000.0,
    idle_setpoint_w=0.0,
    cur_unit=21,
    full={"active": False, "phase": None, "relying_on_peak_unit": 540},
    neg={"active": False},
    spike={"active": False},
    low={"active": True, "start_unit": 20, "end_unit": 24, "breach_unit": 30},
    high={"active": False, "breach_unit": 999999},
    battery_now_kwh=2.0,
    low_threshold_kwh=3.0,
    charge_speed_kw=7.0,
    discharge_speed_kw=10.0,
    all_price=[0.20] * 96,
)
check(
    "Awaiting solar (full charge) never overrides a genuinely active plan's own status",
    status_awaiting_solar_overridden_by_real_action == "Actief",
)

# Holding (the balancing wait) reports like the charging phase, as of
# v0.5.11: "Start charge" until the setpoint readback shows the charge
# applied, then "Actief" (up to v0.5.10 it always said "Start charge").
status_holding_no_setpoint = plans.compute_system_status(
    setpoint_w=0.0,
    idle_setpoint_w=0.0,
    cur_unit=12,
    full={"active": True, "phase": "holding", "hold_start_unit": 10, "hold_end_unit": 18},
    neg={"active": False},
    spike={"active": False},
    low={"active": False, "breach_unit": 999999},
    high={"active": False, "breach_unit": 999999},
    battery_now_kwh=15.0,
    low_threshold_kwh=1.5,
    charge_speed_kw=7.0,
    discharge_speed_kw=10.0,
    all_price=[0.20] * 96,
)
check(
    "system_status shows Start charge while holding with zero setpoint readback",
    status_holding_no_setpoint == "Start charge",
)

status_holding_with_setpoint = plans.compute_system_status(
    setpoint_w=4000.0,
    idle_setpoint_w=0.0,
    cur_unit=12,
    full={"active": True, "phase": "holding", "hold_start_unit": 10, "hold_end_unit": 18},
    neg={"active": False},
    spike={"active": False},
    low={"active": False, "breach_unit": 999999},
    high={"active": False, "breach_unit": 999999},
    battery_now_kwh=15.0,
    low_threshold_kwh=1.5,
    charge_speed_kw=7.0,
    discharge_speed_kw=10.0,
    all_price=[0.20] * 96,
)
check(
    "system_status shows Actief while holding once the setpoint readback has ramped up",
    status_holding_with_setpoint == "Actief",
)

# ---------------------------------------------------------------------------
# display.py
# ---------------------------------------------------------------------------
energy, start_text, stop_text = display.charge_display(
    {"active": False, "phase": None}, {"active": False}, {"active": False}, low_plan, cur_unit=0, now=now_top_of_hour
)
check("charge_display falls through to the low charge plan", energy == round(low_plan["target_kwh"], 2))
check("charge_display produces a start time string", isinstance(start_text, str))

full_scheduled = {"active": True, "phase": "scheduled", "start_unit": 135, "end_unit": 164, "target_kwh": 11.99}
energy_full, start_full, stop_full = display.charge_display(
    full_scheduled, {"active": False}, {"active": False}, low_plan, cur_unit=93, now=now_top_of_hour
)
# 2026.10.33: a scheduled full charge is shown only when it comes first
check(
    "charge_display: a low charge plan that starts before the scheduled full charge is shown first (2026.10.33)",
    energy_full == round(low_plan["target_kwh"], 2),
)
energy_full2, start_full2, stop_full2 = display.charge_display(
    {**full_scheduled, "start_unit": 1}, {"active": False}, {"active": False}, {**low_plan, "start_unit": 20}, cur_unit=0,
    now=now_top_of_hour,
)
check(
    "charge_display: the full charge plan's window when it starts first",
    energy_full2 == 11.99 and start_full2 is not None and stop_full2 is not None,
)

full_holding = {"active": True, "phase": "holding", "hold_start": now_top_of_hour.isoformat(), "hold_minutes": 5.0}
energy_holding, start_holding, stop_holding = display.charge_display(
    full_holding, {"active": False}, {"active": False}, low_plan, cur_unit=0, now=now_top_of_hour
)
check(
    "charge_display falls through to the low charge plan while full charge plan is only holding/balancing",
    energy_holding == round(low_plan["target_kwh"], 2),
)

spike_charge_window = {
    "active": True,
    "charge_start_unit": 60,
    "charge_end_unit": 62,
    "charge_needed_kwh": 1.91,
    "discharge_start_unit": 172,
    "discharge_end_unit": 176,
}
energy_spike_upcoming, start_spike_upcoming, stop_spike_upcoming = display.charge_display(
    {"active": False, "phase": None}, {"active": False}, spike_charge_window, low_plan, cur_unit=50, now=now_top_of_hour
)
check(
    "charge_display shows the spike plan's own charge window while it's still upcoming",
    energy_spike_upcoming == 1.91,
)
energy_spike_past, start_spike_past, stop_spike_past = display.charge_display(
    {"active": False, "phase": None}, {"active": False}, spike_charge_window, low_plan, cur_unit=74, now=now_top_of_hour
)
check(
    "charge_display falls through to the low charge plan once the spike plan's own charge window has "
    "passed, even though the spike plan is still 'active' waiting for its later discharge phase "
    "(regression: a live dump showed a past charge_start_time/charge_stop_time here)",
    energy_spike_past == round(low_plan["target_kwh"], 2),
)

energy_snap, start_snap, stop_snap = display.charge_display(
    {"active": False, "phase": None},
    {"active": False},
    {"active": False},
    {"active": True, "target_kwh": 0.57, "start_unit": 77, "end_unit": 78},
    cur_unit=77,
    now=datetime(2026, 9, 21, 19, 23, 27),
)
check(
    "charge_display snaps the displayed time to the 15-minute price grid instead of carrying "
    "forward 'now''s own minutes/seconds (19:23:27 -> the 19:15 unit boundary, not 19:23)",
    start_snap == "Mon 19:15",
)

next_days = display.next_full_charge_in_days(interval_days=14, time_since_days=20)
check("next_full_charge_in_days floors at 0 when overdue", next_days == 0)

# ---------------------------------------------------------------------------
# compute_full_charge_plan - session cap, multi-day spread, flat-price extension
# ---------------------------------------------------------------------------

# A large deficit + a slow charger would otherwise want a single very long
# window; the session cap (30x the 5-day average hourly usage, floored at
# a 4-hour-equivalent minimum for this session's own charge_speed_kw - see
# below) should limit target_kwh, and units_needed/end_unit should reflect
# the capped figure, not the full deficit. all_price is sized to exactly
# units_needed so there's no room for _extend_flat_price_window to grow
# the window either direction, isolating the cap math from the extension
# logic. Here the raw usage-average cap (9.0 kWh) is actually smaller than
# this charger's 4-hour floor (3.0 kW * 4h = 12.0 kWh), so the floor is
# what ends up binding - 12.0, not 9.0.
capped_plan = plans.compute_full_charge_plan(
    prev=None,
    cur_unit=0,
    now=now_top_of_hour,
    interval_days=14.0,
    time_since_days=20.0,
    soc_now_percent=20.0,
    max_hold_minutes=120.0,
    voltage_diff=None,
    battery_now_kwh=3.0,
    high_threshold_kwh=15.0,
    usage=[0.3] * 120,
    charge_speed_kw=3.0,
    all_price=[0.10] * 18,
    battery_forecast=[3.0] * 5,
    battery_voltage=None,
    target_voltage=55.2,
)
check(
    "compute_full_charge_plan caps a single session's target_kwh at max(30x 5-day avg usage, 4h at charge_speed_kw)",
    capped_plan["session_cap_kwh"] == 12.0 and capped_plan["target_kwh"] == 12.0,
)
check(
    "compute_full_charge_plan's units_needed/end_unit reflect the capped target, not the full 12.3kWh deficit",
    capped_plan["units_needed"] == 18 and capped_plan["end_unit"] == 18,
)

# The 4-hour-minimum floor is what makes charge speed itself a factor in
# whether the cap ever actually binds (added v0.1.17, per Timo: a 10kW
# charger can empty/fill a typical battery in ~3 hours regardless, so a
# cap is unnecessary there, while a 1.8kW charger taking 8+ hours for the
# same energy genuinely needs one). Same deficit/usage in both cases below
# - only charge_speed_kw differs.
fast_charger_plan = plans.compute_full_charge_plan(
    prev=None,
    cur_unit=0,
    now=now_top_of_hour,
    interval_days=14.0,
    time_since_days=20.0,
    soc_now_percent=20.0,
    max_hold_minutes=120.0,
    voltage_diff=None,
    battery_now_kwh=3.0,
    high_threshold_kwh=15.0,
    usage=[0.3] * 120,
    charge_speed_kw=10.0,
    all_price=[0.10] * 6,
    battery_forecast=[3.0] * 5,
    battery_voltage=None,
    target_voltage=55.2,
)
check(
    "compute_full_charge_plan: a fast charger's 4h-floor cap (40 kWh) is well above the deficit, so the cap doesn't bind at all",
    fast_charger_plan["session_cap_kwh"] == 40.0 and fast_charger_plan["target_kwh"] == 12.3,
)

slow_charger_plan = plans.compute_full_charge_plan(
    prev=None,
    cur_unit=0,
    now=now_top_of_hour,
    interval_days=14.0,
    time_since_days=20.0,
    soc_now_percent=20.0,
    max_hold_minutes=120.0,
    voltage_diff=None,
    battery_now_kwh=3.0,
    high_threshold_kwh=15.0,
    usage=[0.3] * 120,
    charge_speed_kw=1.8,
    all_price=[0.10] * 24,
    battery_forecast=[3.0] * 5,
    battery_voltage=None,
    target_voltage=55.2,
)
check(
    "compute_full_charge_plan: a slow charger's usage-average cap (9.0 kWh, above its 7.2 kWh floor) still meaningfully binds",
    slow_charger_plan["session_cap_kwh"] == 9.0 and slow_charger_plan["target_kwh"] == 9.0,
)

low_usage_slow_charger_plan = plans.compute_full_charge_plan(
    prev=None,
    cur_unit=0,
    now=now_top_of_hour,
    interval_days=14.0,
    time_since_days=20.0,
    soc_now_percent=20.0,
    max_hold_minutes=120.0,
    voltage_diff=None,
    battery_now_kwh=3.0,
    high_threshold_kwh=15.0,
    usage=[0.05] * 120,
    charge_speed_kw=1.8,
    all_price=[0.10] * 17,
    battery_forecast=[3.0] * 5,
    battery_voltage=None,
    target_voltage=55.2,
)
check(
    "compute_full_charge_plan: with very low average usage, the 4h floor (7.2 kWh) itself becomes the binding cap, not the tiny 1.5 kWh usage-average figure",
    low_usage_slow_charger_plan["session_cap_kwh"] == 7.2 and low_usage_slow_charger_plan["target_kwh"] == 7.2,
)

# A session-capped window still gets the flat-price extension (v0.1.16 -
# reverts v0.1.15's blanket "never extend a capped session", per Timo:
# the session cap exists to keep the *initial* window search from having
# to reach into meaningfully pricier hours just to fit a large deficit's
# units_needed in one sitting, not to cap total energy delivered outright
# - and the extension can't violate that on its own, since it only ever
# grows into neighbors within the same 8%/EUR 0.02 tolerance (still
# genuinely cheap, never "the expensive part"). So if a long flat-cheap
# valley happens to be available right where a capped session lands,
# using more of it is fine. Same shape as the original live-reported
# scenario (a session capped well below the raw deficit, with a long
# flat near-zero valley available right where the cheapest window lands)
# - here the 4-hour floor (v0.1.17) is what caps this particular session
# at 12.0 kWh/18 units, and the window still extends well past that into
# the flat valley, confirming the floor doesn't disable the extension.
flat_valley_price = [0.03] * 20 + [0.005] * 40 + [0.25] * 20
capped_with_flat_valley = plans.compute_full_charge_plan(
    prev=None,
    cur_unit=0,
    now=now_top_of_hour,
    interval_days=14.0,
    time_since_days=20.0,
    soc_now_percent=15.0,
    max_hold_minutes=120.0,
    voltage_diff=None,
    battery_now_kwh=1.79,
    high_threshold_kwh=15.0,
    usage=[0.21] * 120,
    charge_speed_kw=3.0,
    all_price=flat_valley_price,
    battery_forecast=[1.79] * 5,
    battery_voltage=None,
    target_voltage=55.2,
)
check(
    "compute_full_charge_plan still extends a session-capped window into an available flat-price valley",
    capped_with_flat_valley["end_unit"] - capped_with_flat_valley["start_unit"] > capped_with_flat_valley["units_needed"],
)

# A small deficit that's already under the cap shouldn't be touched by it.
uncapped_plan = plans.compute_full_charge_plan(
    prev=None,
    cur_unit=0,
    now=now_top_of_hour,
    interval_days=14.0,
    time_since_days=20.0,
    soc_now_percent=90.0,
    max_hold_minutes=120.0,
    voltage_diff=None,
    battery_now_kwh=14.5,
    high_threshold_kwh=15.0,
    usage=[0.3] * 120,
    charge_speed_kw=3.0,
    all_price=[0.10] * 2,
    battery_forecast=[14.5] * 5,
    battery_voltage=None,
    target_voltage=55.2,
)
check(
    "compute_full_charge_plan leaves target_kwh alone when it's already under the session cap",
    uncapped_plan["session_cap_kwh"] == 12.0 and uncapped_plan["target_kwh"] == 0.8,
)

# A "charging" session whose window has fully elapsed without reaching
# full should NOT just keep returning prev (the old, run-forever
# behavior) - it should fall through and compute a fresh plan, which is
# what actually lets a too-big charge spread across multiple days.
midway_prev = {
    "active": True,
    "phase": "charging",
    "target_kwh": 9.0,
    "deficit_kwh": 12.0,
    "hold_hour_usage_kwh": 0.3,
    "session_cap_kwh": 9.0,
    "effective_charge_per_unit": 0.675,
    "units_needed": 14,
    "start_unit": 0,
    "end_unit": 5,
}
continued_plan = plans.compute_full_charge_plan(
    prev=midway_prev,
    cur_unit=5,
    now=now_top_of_hour,
    interval_days=14.0,
    time_since_days=20.0,
    soc_now_percent=60.0,
    max_hold_minutes=120.0,
    voltage_diff=None,
    battery_now_kwh=8.0,
    high_threshold_kwh=15.0,
    usage=[0.3] * 120,
    charge_speed_kw=3.0,
    all_price=[0.10] * 20,
    battery_forecast=[8.0] * 5,
    battery_voltage=None,
    target_voltage=55.2,
)
check(
    "compute_full_charge_plan re-plans a fresh session once an elapsed window didn't reach full, instead of running forever",
    continued_plan["phase"] == "scheduled" and continued_plan is not midway_prev,
)

# The same session, still mid-window and not yet full, should keep
# returning the locked-in plan unchanged (existing behavior, unaffected).
still_charging_plan = plans.compute_full_charge_plan(
    prev=midway_prev,
    cur_unit=2,
    now=now_top_of_hour,
    interval_days=14.0,
    time_since_days=20.0,
    soc_now_percent=60.0,
    max_hold_minutes=120.0,
    voltage_diff=None,
    battery_now_kwh=8.0,
    high_threshold_kwh=15.0,
    usage=[0.3] * 120,
    charge_speed_kw=3.0,
    all_price=[0.10] * 20,
    battery_forecast=[8.0] * 5,
    battery_voltage=None,
    target_voltage=55.2,
)
check("compute_full_charge_plan keeps charging unchanged while still inside its locked window", still_charging_plan == midway_prev)

# Reaching full mid-window (or right as the window elapses) always wins
# and moves to holding, regardless of how much window time is left.
full_mid_window_plan = plans.compute_full_charge_plan(
    prev=midway_prev,
    cur_unit=2,
    now=now_top_of_hour,
    interval_days=14.0,
    time_since_days=20.0,
    soc_now_percent=99.6,
    max_hold_minutes=120.0,
    voltage_diff=None,
    battery_now_kwh=14.95,
    high_threshold_kwh=15.0,
    usage=[0.3] * 120,
    charge_speed_kw=3.0,
    all_price=[0.10] * 20,
    battery_forecast=[14.95] * 5,
    battery_voltage=None,
    target_voltage=55.2,
)
check("compute_full_charge_plan moves to holding as soon as full, even mid-window", full_mid_window_plan["phase"] == "holding")
check(
    "compute_full_charge_plan's fresh holding entry (from charging) stamps hold_start_unit/hold_end_unit from cur_unit and max_hold_minutes",
    full_mid_window_plan["hold_start_unit"] == 2 and full_mid_window_plan["hold_end_unit"] == 10,
)

# Reaching the due-and-already-full path (no prior charging session at
# all - e.g. a fresh calibration check right as the battery happens to
# already be full) should stamp the same hold_start_unit/hold_end_unit
# fields, needed by compose_forecast_adjusted to pin the forecast at 100%.
due_and_full_plan = plans.compute_full_charge_plan(
    prev=None,
    cur_unit=10,
    now=now_top_of_hour,
    interval_days=14.0,
    time_since_days=20.0,
    soc_now_percent=99.8,
    max_hold_minutes=120.0,
    voltage_diff=None,
    battery_now_kwh=15.0,
    high_threshold_kwh=15.0,
    usage=[0.3] * 120,
    charge_speed_kw=3.0,
    all_price=[0.10] * 20,
    battery_forecast=[15.0] * 5,
    battery_voltage=None,
    target_voltage=55.2,
)
check(
    "compute_full_charge_plan starts holding directly (skipping scheduled/charging) when already full and due",
    due_and_full_plan["phase"] == "holding" and due_and_full_plan["hold_start_unit"] == 10 and due_and_full_plan["hold_end_unit"] == 18,
)

# Continuing an already-in-progress holding phase must carry its
# hold_start_unit/hold_end_unit forward unchanged from prev, not
# recompute them from the current cycle's cur_unit.
holding_prev = {
    "active": True,
    "phase": "holding",
    "hold_start": now_top_of_hour.isoformat(),
    "hold_minutes": 30.0,
    "hold_start_unit": 10,
    "hold_end_unit": 18,
}
continued_holding_plan = plans.compute_full_charge_plan(
    prev=holding_prev,
    cur_unit=16,
    now=now_top_of_hour + timedelta(minutes=30),
    interval_days=14.0,
    time_since_days=20.0,
    soc_now_percent=99.8,
    max_hold_minutes=120.0,
    voltage_diff=999.0,
    battery_now_kwh=15.0,
    high_threshold_kwh=15.0,
    usage=[0.3] * 120,
    charge_speed_kw=3.0,
    all_price=[0.10] * 20,
    battery_forecast=[15.0] * 5,
    battery_voltage=None,
    target_voltage=55.2,
)
check(
    "compute_full_charge_plan keeps a continuing holding phase's hold_start_unit/hold_end_unit fixed from when holding began",
    continued_holding_plan["hold_start_unit"] == 10 and continued_holding_plan["hold_end_unit"] == 18,
)

# ---------------------------------------------------------------------------
# compute_full_charge_plan - deficit anchored to a forecasted peak or the
# cheapest window, not always to right now (added v0.1.18, per Timo: if
# solar is forecast to raise the battery later - even days out - there's
# no point buying grid energy for a gap solar will close for free; if
# there's no such rise, at least look at the level forecast to exist once
# the cheapest window actually arrives, not the level right now).
# ---------------------------------------------------------------------------

# battery_forecast rises to a peak of 12.0 kWh at hour 6 (unit 24), well
# below the 16.5 kWh overshoot ceiling, then declines - a real but partial
# future rise. The deficit should be anchored to that peak (12.0), not
# today's 5.0 kWh, and the window must be scheduled to *finish by* the
# peak (unit 24) rather than after it - the peak is the optimal moment
# (grid top-up landing right as solar's own rise crests), not a floor to
# wait out. Here the cheapest prices (0.01) happen to sit right before the
# peak anyway, so the window lands at [0, 24).
future_peak_forecast = [6.0, 7.0, 8.0, 9.0, 10.0, 11.0, 12.0, 11.0, 10.0, 9.0]
future_peak_price = [0.01] * 24 + [0.20] * 6 + [0.40] * 10
future_peak_plan = plans.compute_full_charge_plan(
    prev=None,
    cur_unit=0,
    now=now_top_of_hour,
    interval_days=14.0,
    time_since_days=20.0,
    soc_now_percent=33.0,
    max_hold_minutes=120.0,
    voltage_diff=None,
    battery_now_kwh=5.0,
    high_threshold_kwh=16.5,
    usage=[1.0] * 120,
    charge_speed_kw=5.0,
    all_price=future_peak_price,
    battery_forecast=future_peak_forecast,
    battery_voltage=None,
    target_voltage=55.2,
)
check(
    "compute_full_charge_plan anchors the deficit to a genuine future peak (12.0 kWh), not today's 5.0 kWh",
    future_peak_plan["anchor_kwh"] == 12.0 and future_peak_plan["deficit_kwh"] == 4.5 and future_peak_plan["target_kwh"] == 5.5,
)
check(
    "compute_full_charge_plan schedules the window to finish by the peak (deadline), not after it",
    future_peak_plan["start_unit"] == 0 and future_peak_plan["end_unit"] == 24,
)
check(
    "compute_full_charge_plan flags relying_on_peak_unit at the genuine future peak's own unit, for the discharge plan to respect",
    future_peak_plan["relying_on_peak_unit"] == 24,
)

# The same shape, but the forecasted peak (17.0 kWh) now reaches past the
# 16.5 kWh overshoot ceiling - a genuine, sustained surplus, not just a
# graze past 100%. Nothing should be scheduled at all: live SOC crossing
# 99.5% will drive the holding phase on its own once solar gets it there.
overshoot_forecast = [6.0, 7.0, 8.0, 9.0, 10.0, 11.0, 17.0, 16.0, 15.0, 14.0]
overshoot_plan = plans.compute_full_charge_plan(
    prev=None,
    cur_unit=0,
    now=now_top_of_hour,
    interval_days=14.0,
    time_since_days=20.0,
    soc_now_percent=33.0,
    max_hold_minutes=120.0,
    voltage_diff=None,
    battery_now_kwh=6.0,
    high_threshold_kwh=16.5,
    usage=[1.0] * 120,
    charge_speed_kw=5.0,
    all_price=[0.10] * 30,
    battery_forecast=overshoot_forecast,
    battery_voltage=None,
    target_voltage=55.2,
)
check(
    "compute_full_charge_plan schedules nothing when the forecasted peak already reaches the overshoot ceiling on its own",
    overshoot_plan == {"active": False, "phase": None, "relying_on_peak_unit": 24, "retry_after_timeout": False},
)
check(
    "compute_full_charge_plan still flags relying_on_peak_unit even when skipping scheduling entirely - the discharge plan must not sell off a peak this decision is silently counting on",
    overshoot_plan["relying_on_peak_unit"] == 24,
)

# No future rise at all (forecast strictly declines from today's level -
# e.g. no solar) - "now" is effectively the peak. Rather than anchoring to
# right now (10.0 kWh), the deficit should be anchored to whatever the
# battery is forecast to be AT the cheapest available window (unit 20,
# where forecast[5] == 7.5 kWh, lower than today because of ordinary usage
# in the meantime) - producing a bigger, more honest target (10.0 kWh) than
# the naive today-anchored figure would (7.5 kWh).
no_rise_forecast = [10.0 - 0.5 * h for h in range(10)]
no_rise_price = [0.30] * 20 + [0.05] * 10 + [0.30] * 10
no_rise_plan = plans.compute_full_charge_plan(
    prev=None,
    cur_unit=0,
    now=now_top_of_hour,
    interval_days=14.0,
    time_since_days=20.0,
    soc_now_percent=66.0,
    max_hold_minutes=120.0,
    voltage_diff=None,
    battery_now_kwh=10.0,
    high_threshold_kwh=16.5,
    usage=[1.0] * 120,
    charge_speed_kw=5.0,
    all_price=no_rise_price,
    battery_forecast=no_rise_forecast,
    battery_voltage=None,
    target_voltage=55.2,
)
check(
    "compute_full_charge_plan with no future rise anchors to the forecasted level at the cheapest window (7.5 kWh), not today's 10.0 kWh",
    no_rise_plan["anchor_kwh"] == 7.5 and no_rise_plan["anchor_unit"] == 20,
)
check(
    "compute_full_charge_plan's no-future-rise target (10.0 kWh) is bigger than the naive today-anchored figure would be (7.5 kWh)",
    no_rise_plan["target_kwh"] == 10.0 and no_rise_plan["start_unit"] == 20 and no_rise_plan["end_unit"] == 30,
)
check(
    "compute_full_charge_plan leaves relying_on_peak_unit as None for the no-future-rise (cheapest-window) case - there's no future peak there for the discharge plan to protect",
    no_rise_plan["relying_on_peak_unit"] is None,
)

# ---------------------------------------------------------------------------
# compute_full_charge_plan - "full" (the trigger to enter holding) is
# satisfied by SOC>=99.5% OR battery pack voltage within 1.0V of target,
# either one on its own - added per Timo: SOC can drift over time, so pack
# voltage is a second, independent way to notice a genuinely full battery.
# ---------------------------------------------------------------------------

# SOC well below 99.5% (drifted low), but pack voltage already within 1.0V
# of target - should trigger holding on voltage alone, same as due_and_full_plan
# above does via SOC.
voltage_triggered_full_plan = plans.compute_full_charge_plan(
    prev=None,
    cur_unit=10,
    now=now_top_of_hour,
    interval_days=14.0,
    time_since_days=20.0,
    soc_now_percent=90.0,
    max_hold_minutes=120.0,
    voltage_diff=None,
    battery_now_kwh=15.0,
    high_threshold_kwh=15.0,
    usage=[0.3] * 120,
    charge_speed_kw=3.0,
    all_price=[0.10] * 20,
    battery_forecast=[15.0] * 5,
    battery_voltage=54.3,
    target_voltage=55.2,
)
check(
    "compute_full_charge_plan starts holding on pack voltage alone (within 1.0V of target) even though SOC is only 90%",
    voltage_triggered_full_plan["phase"] == "holding",
)

# Just below that 1.0V trigger margin, with SOC still well under 99.5% -
# neither leg fires, so nothing should be forced.
voltage_not_yet_full_plan = plans.compute_full_charge_plan(
    prev=None,
    cur_unit=10,
    now=now_top_of_hour,
    interval_days=14.0,
    time_since_days=20.0,
    soc_now_percent=90.0,
    max_hold_minutes=120.0,
    voltage_diff=None,
    battery_now_kwh=13.0,
    high_threshold_kwh=15.0,
    usage=[0.3] * 120,
    charge_speed_kw=3.0,
    all_price=[0.10] * 20,
    battery_forecast=[13.0] * 5,
    battery_voltage=54.1,
    target_voltage=55.2,
)
check(
    "compute_full_charge_plan does not start holding when pack voltage is still more than 1.0V under target and SOC is under 99.5%",
    voltage_not_yet_full_plan["phase"] != "holding",
)

# A holding phase already in progress (entered via voltage alone, SOC
# still under 99.5%) must NOT auto-confirm balance just because that same
# loose 1.0V voltage reading persists - balance_confirmed_now still
# requires genuine SOC>=99.5% (is_full), which the looser holding-entry
# margin deliberately never substitutes for. It should keep holding,
# waiting for real SOC (or a tighter voltage reading) to confirm.
voltage_triggered_holding_prev = {
    "active": True,
    "phase": "holding",
    "hold_start": now_top_of_hour.isoformat(),
    "hold_minutes": 5.0,
    "hold_start_unit": 10,
    "hold_end_unit": 18,
}
voltage_triggered_still_holding_plan = plans.compute_full_charge_plan(
    prev=voltage_triggered_holding_prev,
    cur_unit=11,
    now=now_top_of_hour + timedelta(minutes=5),
    interval_days=14.0,
    time_since_days=20.0,
    soc_now_percent=90.0,
    max_hold_minutes=120.0,
    voltage_diff=2.0,
    battery_now_kwh=15.0,
    high_threshold_kwh=16.5,
    usage=[0.3] * 120,
    charge_speed_kw=3.0,
    all_price=[0.10] * 20,
    battery_forecast=[15.0] * 5,
    battery_voltage=54.3,
    target_voltage=55.2,
)
check(
    "compute_full_charge_plan's looser 1.0V holding-entry margin doesn't also satisfy balance_confirmed, which still needs genuine SOC>=99.5%",
    voltage_triggered_still_holding_plan == {
        "active": True,
        "phase": "holding",
        "hold_start": voltage_triggered_holding_prev["hold_start"],
        "hold_minutes": 5.0,
        "hold_start_unit": 10,
        "hold_end_unit": 18,
    },
)

# ---------------------------------------------------------------------------
# compute_full_charge_plan - balance_confirmed (three-way AND: SOC, cell
# voltage differential, battery pack voltage vs. target) and
# retry_after_timeout (a timed-out hold defers to the normal flow instead
# of immediately re-forcing another hold). Added per Timo's situation
# 1/situation 2 spec and the "default to normal flow" timeout answer.
# ---------------------------------------------------------------------------

# Situation 1: nothing due, but the battery is genuinely full and all three
# confirmation legs are satisfied together - passively confirmed, no active
# plan forced.
passive_confirmed_plan = plans.compute_full_charge_plan(
    prev=None,
    cur_unit=10,
    now=now_top_of_hour,
    interval_days=14.0,
    time_since_days=1.0,
    soc_now_percent=99.6,
    max_hold_minutes=120.0,
    voltage_diff=5.0,
    battery_now_kwh=15.0,
    high_threshold_kwh=16.5,
    usage=[0.3] * 120,
    charge_speed_kw=3.0,
    all_price=[0.10] * 20,
    battery_forecast=[15.0] * 5,
    battery_voltage=55.2,
    target_voltage=55.2,
)
check(
    "compute_full_charge_plan passively confirms balance (and forces nothing) when full+balanced with nothing due",
    passive_confirmed_plan == {"active": False, "phase": None, "balance_confirmed": True},
)

# Same, but the battery pack voltage hasn't actually reached the target yet
# (still well under target - 0.1V) - SOC and voltage_diff alone are not
# enough, balance_confirmed must stay False.
passive_unconfirmed_plan = plans.compute_full_charge_plan(
    prev=None,
    cur_unit=10,
    now=now_top_of_hour,
    interval_days=14.0,
    time_since_days=1.0,
    soc_now_percent=99.6,
    max_hold_minutes=120.0,
    voltage_diff=5.0,
    battery_now_kwh=15.0,
    high_threshold_kwh=16.5,
    usage=[0.3] * 120,
    charge_speed_kw=3.0,
    all_price=[0.10] * 20,
    battery_forecast=[15.0] * 5,
    battery_voltage=54.0,
    target_voltage=55.2,
)
check(
    "compute_full_charge_plan withholds balance_confirmed when battery voltage hasn't reached target - 0.1V yet",
    passive_unconfirmed_plan == {"active": False, "phase": None, "balance_confirmed": False},
)

# A missing battery_voltage reading must be treated the same conservative
# way as a missing voltage_diff reading - never assume the target's met.
passive_missing_voltage_plan = plans.compute_full_charge_plan(
    prev=None,
    cur_unit=10,
    now=now_top_of_hour,
    interval_days=14.0,
    time_since_days=1.0,
    soc_now_percent=99.6,
    max_hold_minutes=120.0,
    voltage_diff=5.0,
    battery_now_kwh=15.0,
    high_threshold_kwh=16.5,
    usage=[0.3] * 120,
    charge_speed_kw=3.0,
    all_price=[0.10] * 20,
    battery_forecast=[15.0] * 5,
    battery_voltage=None,
    target_voltage=55.2,
)
check(
    "compute_full_charge_plan treats a missing battery_voltage reading as not-yet-confirmed, never as satisfied",
    passive_missing_voltage_plan["balance_confirmed"] is False,
)

# Situation 2: a hold already in progress ends the moment all three legs
# are satisfied together, regardless of how long is left on the timeout.
holding_all_confirmed_prev = {
    "active": True,
    "phase": "holding",
    "hold_start": now_top_of_hour.isoformat(),
    "hold_minutes": 5.0,
    "hold_start_unit": 10,
    "hold_end_unit": 18,
}
holding_confirmed_plan = plans.compute_full_charge_plan(
    prev=holding_all_confirmed_prev,
    cur_unit=11,
    now=now_top_of_hour + timedelta(minutes=5),
    interval_days=14.0,
    time_since_days=20.0,
    soc_now_percent=99.8,
    max_hold_minutes=120.0,
    voltage_diff=2.0,
    battery_now_kwh=15.0,
    high_threshold_kwh=15.0,
    usage=[0.3] * 120,
    charge_speed_kw=3.0,
    all_price=[0.10] * 20,
    battery_forecast=[15.0] * 5,
    battery_voltage=55.5,
    target_voltage=55.2,
)
check(
    "compute_full_charge_plan ends a holding phase as soon as all three legs are genuinely satisfied together",
    holding_confirmed_plan == {"active": False, "phase": None, "balance_confirmed": True},
)

# A hold that times out without ever confirming balance must NOT reset the
# interval (balance_confirmed absent/false) and must flag
# retry_after_timeout, so the very next fresh evaluation doesn't just
# shortcut straight back into another hold.
holding_timeout_prev = {
    "active": True,
    "phase": "holding",
    "hold_start": now_top_of_hour.isoformat(),
    "hold_minutes": 30.0,
    "hold_start_unit": 10,
    "hold_end_unit": 18,
}
holding_timed_out_plan = plans.compute_full_charge_plan(
    prev=holding_timeout_prev,
    cur_unit=18,
    now=now_top_of_hour + timedelta(minutes=125),
    interval_days=14.0,
    time_since_days=20.0,
    soc_now_percent=99.8,
    max_hold_minutes=120.0,
    voltage_diff=999.0,
    battery_now_kwh=15.0,
    high_threshold_kwh=15.0,
    usage=[0.3] * 120,
    charge_speed_kw=3.0,
    all_price=[0.10] * 20,
    battery_forecast=[15.0] * 5,
    battery_voltage=None,
    target_voltage=55.2,
)
check(
    "compute_full_charge_plan flags retry_after_timeout (and not balance_confirmed) when a hold times out unbalanced",
    holding_timed_out_plan == {"active": False, "phase": None, "timed_out": True, "retry_after_timeout": True},
)

# The very next fresh (phase=None) evaluation, still due and still
# genuinely full, must NOT shortcut straight back into holding just
# because retry_after_timeout is set - it falls through to the same
# forward-looking peak/deficit logic used before any charge was ever
# forced. Here battery_now_kwh already equals high_threshold_kwh with a
# flat forecast, so deficit<=0 and nothing gets scheduled either - proving
# holding was genuinely skipped, not just deferred into a scheduled plan.
retry_after_timeout_plan = plans.compute_full_charge_plan(
    prev=holding_timed_out_plan,
    cur_unit=18,
    now=now_top_of_hour + timedelta(minutes=130),
    interval_days=14.0,
    time_since_days=20.0,
    soc_now_percent=99.8,
    max_hold_minutes=120.0,
    voltage_diff=999.0,
    battery_now_kwh=15.0,
    high_threshold_kwh=15.0,
    usage=[0.3] * 120,
    charge_speed_kw=3.0,
    all_price=[0.10] * 20,
    battery_forecast=[15.0] * 5,
    battery_voltage=None,
    target_voltage=55.2,
)
check(
    "compute_full_charge_plan does not immediately re-enter holding on the fresh evaluation right after a timeout, even though SOC is still >=99.5%",
    retry_after_timeout_plan["phase"] is None and retry_after_timeout_plan["active"] is False,
)
check(
    "compute_full_charge_plan carries retry_after_timeout forward across consecutive fresh evaluations, until real progress resets it",
    retry_after_timeout_plan["retry_after_timeout"] is True,
)

# Contrast: the SAME due+genuinely-full scenario, but with no prior timeout
# (prev=None) - the direct, immediate is_full -> holding transition (the
# ORIGINAL, non-timeout situation-2 behavior) must be unaffected by any of
# the above.
fresh_due_and_full_plan = plans.compute_full_charge_plan(
    prev=None,
    cur_unit=18,
    now=now_top_of_hour,
    interval_days=14.0,
    time_since_days=20.0,
    soc_now_percent=99.8,
    max_hold_minutes=120.0,
    voltage_diff=999.0,
    battery_now_kwh=15.0,
    high_threshold_kwh=15.0,
    usage=[0.3] * 120,
    charge_speed_kw=3.0,
    all_price=[0.10] * 20,
    battery_forecast=[15.0] * 5,
    battery_voltage=None,
    target_voltage=55.2,
)
check(
    "compute_full_charge_plan still enters holding immediately on a genuine first-time is_full+due, unaffected by retry_after_timeout logic",
    fresh_due_and_full_plan["phase"] == "holding",
)

# compute_high_discharge_plan's suppress_new - blocks scheduling a brand new
# discharge window while the full-charge plan is relying on the same future
# solar peak this function would otherwise sell surplus down from (see
# coordinator.py's suppress_high_discharge wiring), without disturbing a
# discharge window that's already locked in and in progress.
discharge_forecast_with_spike = [6.0] * 5 + [20.0] * 60  # breaches high_threshold almost immediately
suppressed_discharge_plan = plans.compute_high_discharge_plan(
    prev=None,
    cur_unit=0,
    forecast_with_spike=discharge_forecast_with_spike,
    now=now_top_of_hour,
    discharge_speed_kw=5.0,
    high_threshold_kwh=16.5,
    low_threshold_kwh=1.0,
    usage=[1.0] * 120,
    all_price=[0.10] * 96,
    planning_horizon_hours=72,
    battery_now_kwh=6.0,  # irrelevant: suppress_new short-circuits before this is used
    suppress_new=True,
)
check(
    "compute_high_discharge_plan's suppress_new blocks scheduling a brand new discharge window",
    suppressed_discharge_plan == {"active": False, "breach_unit": 999999, "suppressed_by_full_charge": True},
)
unsuppressed_discharge_plan = plans.compute_high_discharge_plan(
    prev=None,
    cur_unit=0,
    forecast_with_spike=discharge_forecast_with_spike,
    now=now_top_of_hour,
    discharge_speed_kw=5.0,
    high_threshold_kwh=16.5,
    low_threshold_kwh=1.0,
    usage=[1.0] * 120,
    all_price=[0.10] * 96,
    planning_horizon_hours=72,
    battery_now_kwh=discharge_forecast_with_spike[0],
)
check(
    "compute_high_discharge_plan schedules normally when suppress_new is left at its default (False)",
    unsuppressed_discharge_plan["active"] is True,
)
locked_in_discharge_plan = plans.compute_high_discharge_plan(
    prev=unsuppressed_discharge_plan,
    cur_unit=unsuppressed_discharge_plan["start_unit"],
    forecast_with_spike=discharge_forecast_with_spike,
    now=now_top_of_hour,
    discharge_speed_kw=5.0,
    high_threshold_kwh=16.5,
    low_threshold_kwh=1.0,
    usage=[1.0] * 120,
    all_price=[0.10] * 96,
    planning_horizon_hours=72,
    # Same reading as unsuppressed_discharge_plan's own - stays above its
    # target_energy_kwh (target not yet reached), so target_reached is
    # still False on both sides and the exact-equality check below holds.
    battery_now_kwh=discharge_forecast_with_spike[0],
    suppress_new=True,
)
check(
    "compute_high_discharge_plan's suppress_new doesn't cut off a discharge window already locked in and in progress",
    locked_in_discharge_plan == unsuppressed_discharge_plan,
)

# The discharge plan's low-threshold cap must only count low points from the
# sale onward. Live report (15 kWh battery, thresholds 4.5/16.5, 3 kW
# discharge): the lowest point anywhere was 5.34 kWh at 05:00, capping the
# sale at 0.84 kWh - but the sale itself was at 19:45 that evening, and the
# lowest point after it was 9.5 kWh, leaving room for the full 1.79 kWh.
live_sale_forecast = [7.55, 8.01, 8.19, 7.99, 7.3, 6.76, 6.44, 6.27, 6.18, 6.1, 6.02, 5.94, 5.85, 5.77, 5.7, 5.63,
                      5.5, 5.34, 6.02, 7.31, 8.65, 10.08, 11.39, 12.49, 13.16, 13.42, 13.32, 12.9, 12.05, 11.43, 10.9,
                      10.61, 10.51, 10.41, 10.32, 10.24, 10.15, 10.06, 9.98, 9.91, 9.72, 9.5, 10.3, 11.69, 13.21, 14.81,
                      16.18, 17.34, 18.07, 18.29, 18.1, 17.66, 17.01, 16.6, 16.27, 15.89, 15.74, 15.65, 15.58, 15.51,
                      15.42, 15.34, 15.27, 15.2, 15.13, 15.06, 14.98, 14.97, 15.17, 15.22, 15.47, 15.6, 15.94, 16.11]
live_sale_prices = [0.10] * 192
live_sale_prices[174:177] = [0.259, 0.288, 0.273]  # the evening's priciest 45 minutes, well after the 05:00 low point
live_sale_plan = plans.compute_high_discharge_plan(
    None,
    cur_unit=59,
    forecast_with_spike=live_sale_forecast,
    now=datetime(2026, 9, 23, 14, 49),
    discharge_speed_kw=3.0,
    high_threshold_kwh=16.5,
    low_threshold_kwh=4.5,
    usage=[0.234] * 121,
    all_price=live_sale_prices,
    planning_horizon_hours=72,
    battery_now_kwh=7.46,
)
check(
    "discharge plan ignores low points before the sale: sells the full 1.79 kWh surplus at 19:30-20:15, not a 0.84 kWh capped amount",
    live_sale_plan["surplus_kwh"] == 1.79
    and live_sale_plan["capped_by_low_limit"] is False
    and live_sale_plan["low_point_after_sale_kwh"] == 9.5
    and live_sale_plan["start_unit"] == 174,
)

# ...but a low point AFTER the sale still caps it: priciest slot in hour 0,
# followed by a 6.0 kWh night dip before the peak (20.0 vs a 16.5 ceiling).
dip_after_sale_prices = [0.50] * 4 + [0.10] * 44
dip_after_sale_plan = plans.compute_high_discharge_plan(
    None,
    cur_unit=0,
    forecast_with_spike=[10.0, 10.0, 6.0, 6.0, 6.0, 6.0, 12.0, 18.0, 20.0],
    now=now_top_of_hour,
    discharge_speed_kw=10.0,
    high_threshold_kwh=16.5,
    low_threshold_kwh=4.5,
    usage=usage_flat,
    all_price=dip_after_sale_prices,
    planning_horizon_hours=72,
    battery_now_kwh=10.0,
)
check(
    "discharge plan still caps a sale by a low point that comes after it (6.0 - 4.5 = 1.5 kWh in the pricey hour 0)",
    dip_after_sale_plan["start_unit"] == 0 and dip_after_sale_plan["block_kwh"] == 1.5
    and dip_after_sale_plan["low_point_after_sale_kwh"] == 6.0,
)
# 2026.10.10 (blocks): the rest of the surplus is sold after that low point - the full 3.5 kWh in total
check(
    "discharge plan sells the rest after the low point in a second block (3.5 kWh in total, not capped)",
    dip_after_sale_plan["surplus_kwh"] == 3.5 and dip_after_sale_plan["capped_by_low_limit"] is False
    and len(dip_after_sale_plan["blocks"]) == 2 and dip_after_sale_plan["blocks"][1]["start_unit"] >= 20
    and dip_after_sale_plan["blocks"][1]["kwh"] == 2.0,
)

# The sale floor is the low threshold + the Safety buffer (v0.2.17): with a
# 0.5 kWh buffer the same scenario may only sell down to 5.0, so
# 6.0 - 5.0 = 1.0 kWh - never down to the bare 4.5 kWh low threshold.
dip_after_sale_mct_plan = plans.compute_high_discharge_plan(
    None,
    cur_unit=0,
    forecast_with_spike=[10.0, 10.0, 6.0, 6.0, 6.0, 6.0, 12.0, 18.0, 20.0],
    now=now_top_of_hour,
    discharge_speed_kw=10.0,
    high_threshold_kwh=16.5,
    low_threshold_kwh=4.5,
    usage=usage_flat,
    all_price=dip_after_sale_prices,
    planning_horizon_hours=72,
    battery_now_kwh=10.0,
    safety_buffer_kwh=0.5,
)
check(
    "discharge plan never sells into the safety buffer above the low threshold (1.0 kWh, not 1.5)",
    dip_after_sale_mct_plan["block_kwh"] == 1.0 and dip_after_sale_mct_plan["sale_floor_kwh"] == 5.0,
)
# ...and no buffer sells right down to the low threshold.
dip_after_sale_low_mct_plan = plans.compute_high_discharge_plan(
    None,
    cur_unit=0,
    forecast_with_spike=[10.0, 10.0, 6.0, 6.0, 6.0, 6.0, 12.0, 18.0, 20.0],
    now=now_top_of_hour,
    discharge_speed_kw=10.0,
    high_threshold_kwh=16.5,
    low_threshold_kwh=4.5,
    usage=usage_flat,
    all_price=dip_after_sale_prices,
    planning_horizon_hours=72,
    battery_now_kwh=10.0,
    safety_buffer_kwh=0.0,
)
check(
    "discharge plan's sale floor is the bare low threshold with no safety buffer",
    dip_after_sale_low_mct_plan["block_kwh"] == 1.5 and dip_after_sale_low_mct_plan["sale_floor_kwh"] == 4.5,
)

# When the priciest slot sits just before a low point that almost blocks the
# sale, selling after that low point instead (a cheaper slot) can sell the
# full surplus - that option wins.
after_dip_plan = plans.compute_high_discharge_plan(
    None,
    cur_unit=0,
    forecast_with_spike=[8.0, 4.6, 8.0, 12.0, 18.0, 20.0, 19.0],
    now=now_top_of_hour,
    discharge_speed_kw=10.0,
    high_threshold_kwh=16.5,
    low_threshold_kwh=4.5,
    usage=usage_flat,
    all_price=dip_after_sale_prices,
    planning_horizon_hours=72,
    battery_now_kwh=8.0,
)
check(
    "discharge plan moves the sale after a blocking low point when that lets it sell the full surplus",
    after_dip_plan["surplus_kwh"] == 3.5 and after_dip_plan["capped_by_low_limit"] is False
    and after_dip_plan["blocks"][-1]["start_unit"] >= 8 and after_dip_plan["blocks"][-1]["kwh"] >= 3.4,
)

# _extend_flat_price_window - the houseboat-style "extend into a flat
# block" heuristic (8% relative OR EUR 0.02 absolute, whichever is easier).
ext_start, ext_end = plans._extend_flat_price_window([1.00, 1.03], start=0, end=1, min_start=0)
check(
    "_extend_flat_price_window extends via the 8% relative tolerance even when the absolute diff exceeds EUR 0.02",
    (ext_start, ext_end) == (0, 2),
)

mixed_prices = [0.50, 0.10, 0.10, 0.10, 0.105, 0.30, 0.30]
ext2_start, ext2_end = plans._extend_flat_price_window(mixed_prices, start=1, end=4, min_start=0)
check(
    "_extend_flat_price_window extends forward via the EUR 0.02 absolute tolerance and stops at the next real jump",
    (ext2_start, ext2_end) == (1, 5),
)
check(
    "_extend_flat_price_window doesn't extend backward into a much higher price just because it's adjacent",
    ext2_start == 1,
)

flat_prices = [0.10, 0.10, 0.10, 0.10]
ext3_start, _ = plans._extend_flat_price_window(flat_prices, start=2, end=3, min_start=2)
check("_extend_flat_price_window never grows backward past min_start, even into an equally cheap unit", ext3_start == 2)

flat_prices_long = [0.10, 0.10, 0.10, 0.10, 0.10, 0.10]
_, ext4_end = plans._extend_flat_price_window(flat_prices_long, start=0, end=1, min_start=0, max_end=4)
check(
    "_extend_flat_price_window's optional max_end stops the rightward extension at a deadline, even into equally cheap units beyond it",
    ext4_end == 4,
)
_, ext5_end = plans._extend_flat_price_window(flat_prices_long, start=0, end=1, min_start=0)
check(
    "_extend_flat_price_window still extends to the end of the array when max_end is left at its default (None)",
    ext5_end == 6,
)

# ---------------------------------------------------------------------------
# compute_system_status - regression for a live report: at exactly a low
# charge plan's own start_unit, with a spike plan still nominally "active"
# (waiting on a later discharge phase, its own charge window already past
# or - as in the live report - a zero-length/zero-kWh no-op window), the
# state stayed "Standby" instead of "Start charge". Same root cause already
# fixed in display.charge_display (v0.1.30) and the dashboard charts
# (v0.1.31), just never carried over to this function - previously untested
# by this suite at all.
# ---------------------------------------------------------------------------
status_full = {"active": False, "phase": None, "balance_confirmed": False}
status_neg = {"active": False}
status_high = {"active": False, "breach_unit": 999999}
status_all_price = [0.10] * 160

spike_gap_plan = {
    "active": True,
    "charge_start_unit": 34,
    "charge_end_unit": 34,
    "discharge_start_unit": 76,
    "discharge_end_unit": 81,
}
low_plan_starting_now = {"active": True, "start_unit": 55, "end_unit": 56, "breach_unit": 128}
status_at_low_start = plans.compute_system_status(
    setpoint_w=0.0,
    idle_setpoint_w=0.0,
    cur_unit=55,
    full=status_full,
    neg=status_neg,
    spike=spike_gap_plan,
    low=low_plan_starting_now,
    high=status_high,
    battery_now_kwh=24.87,
    low_threshold_kwh=3,
    charge_speed_kw=7.0,
    discharge_speed_kw=10.0,
    all_price=status_all_price,
)
check(
    "compute_system_status falls through a spike plan's own charge/discharge gap to report the low charge plan's 'Start charge', "
    "instead of masking it with a blanket 'Standby' (regression: a live dump showed Standby exactly at the low plan's start_unit)",
    status_at_low_start == "Start charge",
)

# The spike plan's own charge window must still take priority and report
# correctly while it's genuinely current, unaffected by the fix above.
spike_charging_now = {
    "active": True,
    "charge_start_unit": 50,
    "charge_end_unit": 56,
    "discharge_start_unit": 76,
    "discharge_end_unit": 81,
}
status_spike_charging = plans.compute_system_status(
    setpoint_w=0.0,
    idle_setpoint_w=0.0,
    cur_unit=55,
    full=status_full,
    neg=status_neg,
    spike=spike_charging_now,
    low={"active": False, "breach_unit": 999999},
    high=status_high,
    battery_now_kwh=24.87,
    low_threshold_kwh=3,
    charge_speed_kw=7.0,
    discharge_speed_kw=10.0,
    all_price=status_all_price,
)
check(
    "compute_system_status still reports 'Start charge' for the spike plan's own currently-active charge window",
    status_spike_charging == "Start charge",
)

# And its discharge window, once reached, still takes priority over the
# fallthrough - the fix only changes what happens in the gap between them.
status_spike_discharging = plans.compute_system_status(
    setpoint_w=0.0,
    idle_setpoint_w=0.0,
    cur_unit=78,
    full=status_full,
    neg=status_neg,
    spike=spike_gap_plan,
    low={"active": False, "breach_unit": 999999},
    high=status_high,
    battery_now_kwh=24.87,
    low_threshold_kwh=3,
    charge_speed_kw=7.0,
    discharge_speed_kw=10.0,
    all_price=status_all_price,
)
check(
    "compute_system_status still reports 'Start spike discharge' for the spike plan's own currently-active discharge window",
    status_spike_discharging == "Start spike discharge",
)

# cell_voltage_differential_mv - the low/high individual-cell-voltage
# alternative to a BMS's own differential sensor (added with the
# low/high cell voltage config option).
diff_mv = display.cell_voltage_differential_mv(low_v=3.285, high_v=3.301)
check(
    "cell_voltage_differential_mv converts volts to millivolts, not just subtracts",
    diff_mv == 16.0,
)
check(
    "cell_voltage_differential_mv is None when either reading is unavailable (low)",
    display.cell_voltage_differential_mv(low_v=None, high_v=3.301) is None,
)
check(
    "cell_voltage_differential_mv is None when either reading is unavailable (high)",
    display.cell_voltage_differential_mv(low_v=3.285, high_v=None) is None,
)

# negative_price_status_text - mirrors spike_status_text, exposed as its
# own "Negative price status" sensor the same way spike already was.
neg_status_active = display.negative_price_status_text(
    {"active": True, "threshold": -0.02, "achievable_charge_kwh": 4.5}
)
check(
    "negative_price_status_text shows the threshold and achievable charge while active",
    neg_status_active == "Active (below €-0.02, 4.5 kWh)",
)
check(
    "negative_price_status_text is 'Inactive' when the plan isn't active",
    display.negative_price_status_text({"active": False}) == "Inactive",
)

# ---------------------------------------------------------------------------
# usage_forecast.py - calculated household usage forecast (no HA needed:
# operates on a plain dict of pre-fetched hourly cumulative sums, the same
# shape statistics_source.py produces from the real recorder)
# ---------------------------------------------------------------------------
HOUR_S = 3600
WEEK_S = 7 * 24 * HOUR_S
usage_now = now_top_of_hour  # 2026-09-16 14:00:00, top of hour
usage_base_epoch = int(usage_now.replace(minute=0, second=0, microsecond=0).timestamp())


def _hist_epoch(weeks_back: int) -> int:
    return usage_base_epoch - weeks_back * WEEK_S


hourly_sums = {"sensor.solar": {}, "sensor.import": {}, "sensor.export": {}, "sensor.batt_charge": {}, "sensor.batt_discharge": {}}

# 1 week back: a complete sample. solar +2.0, import +3.0, export +0.5,
# battery charge +1.0, battery discharge +0.2
# consumption = solar + import + discharge - export - charge = 3.7
e1 = _hist_epoch(1)
hourly_sums["sensor.solar"][e1] = 100.0
hourly_sums["sensor.solar"][e1 - HOUR_S] = 98.0
hourly_sums["sensor.import"][e1] = 50.0
hourly_sums["sensor.import"][e1 - HOUR_S] = 47.0
hourly_sums["sensor.export"][e1] = 10.5
hourly_sums["sensor.export"][e1 - HOUR_S] = 10.0
hourly_sums["sensor.batt_charge"][e1] = 5.0
hourly_sums["sensor.batt_charge"][e1 - HOUR_S] = 4.0
hourly_sums["sensor.batt_discharge"][e1] = 2.2
hourly_sums["sensor.batt_discharge"][e1 - HOUR_S] = 2.0

# 2 weeks back: deliberately missing the export entity's data entirely, to
# verify a week with any missing term is dropped from the average outright
# (not coalesced to a 0 contribution - the fix over the original's SQL).
e2 = _hist_epoch(2)
hourly_sums["sensor.solar"][e2] = 30.0
hourly_sums["sensor.solar"][e2 - HOUR_S] = 29.0
hourly_sums["sensor.import"][e2] = 20.0
hourly_sums["sensor.import"][e2 - HOUR_S] = 16.0
hourly_sums["sensor.batt_charge"][e2] = 8.0
hourly_sums["sensor.batt_charge"][e2 - HOUR_S] = 8.0
hourly_sums["sensor.batt_discharge"][e2] = 3.0
hourly_sums["sensor.batt_discharge"][e2 - HOUR_S] = 3.0
# sensor.export has no entries at all for week 2 - that week's sample must
# be dropped, not treated as a 0 export delta.

result = usage_forecast.compute_usage_forecast(
    hourly_sums,
    import_entities=["sensor.import"],
    export_entities=["sensor.export"],
    solar_entities=["sensor.solar"],
    battery_charge_entity="sensor.batt_charge",
    battery_discharge_entity="sensor.batt_discharge",
    now=usage_now,
    forecast_hours=3,
    lookback_weeks=2,
)
check("compute_usage_forecast returns the requested number of hours", len(result) == 3)
check(
    "h0 averages only the complete week - the week with missing export data is skipped, not zeroed",
    result[0] == 3.7,
)
check("hours with no historical data at all fall back to 0.0", result[1] == 0.0 and result[2] == 0.0)

# Dual-tariff import + multiple solar arrays: every configured entity in a
# list is summed together for that term, so a 1-sensor or 2-sensor meter
# both work without the user needing to pre-combine them.
hourly_sums["sensor.import_t1"] = {e1: 10.0, e1 - HOUR_S: 8.0}  # delta 2.0
hourly_sums["sensor.import_t2"] = {e1: 6.0, e1 - HOUR_S: 4.5}  # delta 1.5
hourly_sums["sensor.solar_array2"] = {e1: 5.0, e1 - HOUR_S: 4.0}  # delta 1.0
multi_result = usage_forecast.compute_usage_forecast(
    hourly_sums,
    import_entities=["sensor.import_t1", "sensor.import_t2"],
    export_entities=[],
    solar_entities=["sensor.solar_array2"],
    battery_charge_entity=None,
    battery_discharge_entity=None,
    now=usage_now,
    forecast_hours=1,
    lookback_weeks=1,
)
check("multiple import/solar entities in one category are summed together", multi_result[0] == 4.5)

# ---------------------------------------------------------------------------
# usage_forecast.py - direct consumption-meter usage forecast (no
# solar/import/export/battery balance identity involved at all)
# ---------------------------------------------------------------------------
consumption_sums = {"sensor.consumption": {}, "sensor.consumption_annex": {}}
# 1 week back: two consumption sensors (e.g. main house + a separate annex
# submeter) - their deltas should simply be summed, same as a multi-entity
# import/solar list in the calculated path above.
consumption_sums["sensor.consumption"][e1] = 40.0
consumption_sums["sensor.consumption"][e1 - HOUR_S] = 38.5  # delta 1.5
consumption_sums["sensor.consumption_annex"][e1] = 12.2
consumption_sums["sensor.consumption_annex"][e1 - HOUR_S] = 12.0  # delta 0.2
# 2 weeks back: missing entirely for the annex meter - that week must be
# dropped from the average, not treated as a 0 contribution from it.
consumption_sums["sensor.consumption"][e2] = 25.0
consumption_sums["sensor.consumption"][e2 - HOUR_S] = 24.0  # delta 1.0

consumption_result = usage_forecast.compute_usage_forecast_from_consumption(
    consumption_sums,
    consumption_entities=["sensor.consumption", "sensor.consumption_annex"],
    now=usage_now,
    forecast_hours=3,
    lookback_weeks=2,
)
check("compute_usage_forecast_from_consumption returns the requested number of hours", len(consumption_result) == 3)
check(
    "h0 sums both consumption sensors and averages only the complete week",
    consumption_result[0] == 1.7,
)
check(
    "compute_usage_forecast_from_consumption needs no solar/import/export/battery entities at all",
    consumption_result[1] == 0.0 and consumption_result[2] == 0.0,
)

# ---------------------------------------------------------------------------
# usage_forecast.py - Energy-dashboard usage source: mapping HA's Energy
# dashboard preferences onto the energy-balance identity's statistic lists
# ---------------------------------------------------------------------------
# Legacy grid shape: one "grid" entry with flow_from/flow_to arrays (here a
# dual-tariff meter - two imports, two exports).
legacy_prefs = {
    "energy_sources": [
        {
            "type": "grid",
            "flow_from": [{"stat_energy_from": "sensor.import_t1"}, {"stat_energy_from": "sensor.import_t2"}],
            "flow_to": [{"stat_energy_to": "sensor.export_t1"}, {"stat_energy_to": "sensor.export_t2"}],
        },
        {"type": "solar", "stat_energy_from": "sensor.solar"},
        {"type": "battery", "stat_energy_from": "sensor.batt_discharge", "stat_energy_to": "sensor.batt_charge"},
        {"type": "gas", "stat_energy_from": "sensor.gas"},
    ],
    "device_consumption": [{"stat_consumption": "sensor.fridge"}],
}
check(
    "energy_prefs_to_sources maps the legacy flow_from/flow_to grid shape, solar and battery (battery from = discharge, to = charge), and ignores gas/devices",
    usage_forecast.energy_prefs_to_sources(legacy_prefs)
    == {
        "import": ["sensor.import_t1", "sensor.import_t2"],
        "export": ["sensor.export_t1", "sensor.export_t2"],
        "solar": ["sensor.solar"],
        "battery_charge": ["sensor.batt_charge"],
        "battery_discharge": ["sensor.batt_discharge"],
    },
)

# Current grid shape: one "grid" entry per connection, stat_energy_from/_to
# directly on it (export optional); multiple solar arrays and batteries;
# an external statistic id (colon form) passes straight through.
unified_prefs = {
    "energy_sources": [
        {"type": "grid", "stat_energy_from": "tibber:energy_consumption", "stat_energy_to": "sensor.export"},
        {"type": "grid", "stat_energy_from": "sensor.import_annex"},
        {"type": "solar", "stat_energy_from": "sensor.solar_east"},
        {"type": "solar", "stat_energy_from": "sensor.solar_west"},
        {"type": "battery", "stat_energy_from": "sensor.b1_out", "stat_energy_to": "sensor.b1_in"},
        {"type": "battery", "stat_energy_from": "sensor.b2_out", "stat_energy_to": "sensor.b2_in"},
        {"type": "water", "stat_energy_from": "sensor.water"},
    ],
}
check(
    "energy_prefs_to_sources maps the current one-entry-per-grid-connection shape, multiple solar arrays/batteries, and external statistic ids",
    usage_forecast.energy_prefs_to_sources(unified_prefs)
    == {
        "import": ["tibber:energy_consumption", "sensor.import_annex"],
        "export": ["sensor.export"],
        "solar": ["sensor.solar_east", "sensor.solar_west"],
        "battery_charge": ["sensor.b1_in", "sensor.b2_in"],
        "battery_discharge": ["sensor.b1_out", "sensor.b2_out"],
    },
)
check(
    "energy_prefs_to_sources returns empty lists (not a crash) when the Energy dashboard can't be read or is unconfigured",
    usage_forecast.energy_prefs_to_sources(None)
    == {"import": [], "export": [], "solar": [], "battery_charge": [], "battery_discharge": []}
    and usage_forecast.energy_prefs_to_sources({"energy_sources": []})["import"] == [],
)
check(
    "energy_prefs_to_sources drops duplicates and blanks",
    usage_forecast.energy_prefs_to_sources(
        {
            "energy_sources": [
                {"type": "grid", "flow_from": [{"stat_energy_from": "sensor.import"}, {"stat_energy_from": ""}]},
                {"type": "grid", "stat_energy_from": "sensor.import", "stat_energy_to": None},
            ]
        }
    )["import"]
    == ["sensor.import"],
)

# End-to-end: the Energy-dashboard mapping fed into compute_usage_forecast
# gives exactly the same answer as the equivalent hand-picked config (week
# 1's complete sample from the calculated-usage fixtures above: 3.7).
dashboard_sources = usage_forecast.energy_prefs_to_sources(
    {
        "energy_sources": [
            {"type": "grid", "stat_energy_from": "sensor.import", "stat_energy_to": "sensor.export"},
            {"type": "solar", "stat_energy_from": "sensor.solar"},
            {"type": "battery", "stat_energy_from": "sensor.batt_discharge", "stat_energy_to": "sensor.batt_charge"},
        ]
    }
)
dashboard_result = usage_forecast.compute_usage_forecast(
    hourly_sums,
    dashboard_sources["import"],
    dashboard_sources["export"],
    dashboard_sources["solar"],
    dashboard_sources["battery_charge"],
    dashboard_sources["battery_discharge"],
    now=usage_now,
    forecast_hours=1,
    lookback_weeks=1,
)
check("the Energy-dashboard source gives the same usage as the equivalent hand-picked config", dashboard_result[0] == 3.7)

# Multiple batteries (only possible via the Energy dashboard): every
# battery's charge is subtracted and every battery's discharge added.
hourly_sums["sensor.batt2_charge"] = {e1: 3.5, e1 - HOUR_S: 3.0}  # delta 0.5
hourly_sums["sensor.batt2_discharge"] = {e1: 1.3, e1 - HOUR_S: 1.0}  # delta 0.3
two_battery_result = usage_forecast.compute_usage_forecast(
    hourly_sums,
    import_entities=["sensor.import"],
    export_entities=["sensor.export"],
    solar_entities=["sensor.solar"],
    battery_charge_entity=["sensor.batt_charge", "sensor.batt2_charge"],
    battery_discharge_entity=["sensor.batt_discharge", "sensor.batt2_discharge"],
    now=usage_now,
    forecast_hours=1,
    lookback_weeks=1,
)
# 2.0 solar + 3.0 import + (0.2 + 0.3) discharge - 0.5 export - (1.0 + 0.5) charge = 3.5
check("compute_usage_forecast sums every battery's charge/discharge when given lists", two_battery_result[0] == 3.5)

# Usage-forecast cache: h0 is the hour the forecast was computed in, so it
# must be recomputed exactly when the hour changes - not before (nothing it
# depends on changes within the hour), and not later (a live dump at 19:04
# still showed the 18:00 value at h0 under the old 55-minute age limit).
computed_1810 = datetime(2026, 9, 23, 18, 10)
check(
    "usage cache is still fresh later in the same hour, even past the old 55-minute limit",
    usage_forecast.usage_cache_is_stale(computed_1810, datetime(2026, 9, 23, 18, 59, 59)) is False,
)
check(
    "usage cache goes stale as soon as the hour changes",
    usage_forecast.usage_cache_is_stale(computed_1810, datetime(2026, 9, 23, 19, 0, 5)) is True,
)
check(
    "usage cache with no computation yet is stale",
    usage_forecast.usage_cache_is_stale(None, datetime(2026, 9, 23, 19, 4)) is True,
)

# ---------------------------------------------------------------------------
# Direct control (v0.2.14): the action behind the Status, and control.py
# ---------------------------------------------------------------------------
def _status_action(setpoint_w=0.0, cur_unit=21, full=None, neg=None, spike=None, low=None, high=None, idle_setpoint_w=0.0):
    return plans.compute_system_status_and_action(
        setpoint_w=setpoint_w,
        idle_setpoint_w=idle_setpoint_w,
        cur_unit=cur_unit,
        full=full or {"active": False, "phase": None},
        neg=neg or {"active": False},
        spike=spike or {"active": False},
        low=low or {"active": False, "breach_unit": 999999},
        high=high or {"active": False, "breach_unit": 999999},
        battery_now_kwh=10.0,
        low_threshold_kwh=3.0,
        charge_speed_kw=7.0,
        discharge_speed_kw=10.0,
        all_price=[0.20] * 96,
    )


LOW_WINDOW = {"active": True, "start_unit": 20, "end_unit": 24, "breach_unit": 30}
HIGH_WINDOW = {"active": True, "start_unit": 20, "end_unit": 24, "breach_unit": 30}
check("action: idle when nothing is going on", _status_action() == ("Standby", "idle"))
check("action: charge when a low charge window opens", _status_action(low=LOW_WINDOW) == ("Start charge", "charge"))
check(
    "action: 'Actief' in a charge window keeps charging",
    _status_action(setpoint_w=7000.0, low=LOW_WINDOW) == ("Actief", "charge"),
)
check(
    "action: 'Actief' in a discharge window keeps discharging",
    _status_action(setpoint_w=-10000.0, high=HIGH_WINDOW) == ("Actief", "discharge"),
)
check(
    "action: idle once the charge target is reached mid-window",
    _status_action(setpoint_w=7000.0, low={**LOW_WINDOW, "target_reached": True}) == ("Stop", "idle"),
)
check(
    "action: idle after the discharge window with the setpoint still engaged",
    _status_action(setpoint_w=-10000.0, cur_unit=25, high=HIGH_WINDOW) == ("Stop", "idle"),
)
NEG = {
    "active": True,
    "charge_start_unit": 40, "charge_end_unit": 44,
    "discharge_start_unit": 30, "discharge_end_unit": 32,
    "solar_export_start_unit": 34, "solar_export_end_unit": 36,
}
check("action: negative price charge", _status_action(cur_unit=41, neg=NEG)[1] == "negative_price_charge")
check("action: negative plan's pre-discharge is a normal discharge", _status_action(cur_unit=30, neg=NEG)[1] == "discharge")
check("action: negative plan's solar export is steered (2026.10.41)", _status_action(cur_unit=35, neg=NEG) == ("Solar export", "solar_export"))
SPIKE = {"active": True, "charge_start_unit": 10, "charge_end_unit": 12, "discharge_start_unit": 70, "discharge_end_unit": 72}
check("action: spike charge leg is a normal charge", _status_action(cur_unit=11, spike=SPIKE)[1] == "charge")
check("action: spike discharge", _status_action(cur_unit=70, spike=SPIKE) == ("Start spike discharge", "spike_discharge"))
check(
    "action: full charge holding keeps charging",
    _status_action(full={"active": True, "phase": "holding"}) == ("Start charge", "charge"),
)
check(
    "action: full charge scheduled is idle",
    _status_action(full={"active": True, "phase": "scheduled"}) == ("Full charge scheduled", "idle"),
)
check(
    "action: awaiting solar (full charge) is idle",
    _status_action(full={"active": False, "phase": None, "relying_on_peak_unit": 60}) == ("Awaiting solar (full charge)", "idle"),
)
check(
    "compute_system_status still returns only the Status string",
    plans.compute_system_status(0.0, 0.0, 21, {"active": False, "phase": None}, {"active": False}, {"active": False},
                                LOW_WINDOW, {"active": False, "breach_unit": 999999}, 10.0, 3.0, 7.0, 10.0, [0.2] * 96)
    == "Start charge",
)
check(
    "a non-zero idle value (-300 W) counts as idle for the Status",
    _status_action(setpoint_w=-300.0, cur_unit=25, low=LOW_WINDOW, idle_setpoint_w=-300.0) == ("Standby", "idle")
    and _status_action(setpoint_w=-300.0, cur_unit=25, low=LOW_WINDOW, idle_setpoint_w=0.0) == ("Stop", "idle"),
)

speeds = dict(charge_speed_kw=7.0, discharge_speed_kw=10.0, negative_price_charge_speed_kw=14.0,
              spike_discharge_speed_kw=15.0)
check("power: charge uses the charge speed", control.action_power_kw("charge", **speeds) == 7.0)
check("power: discharge is negative at the discharge speed", control.action_power_kw("discharge", **speeds) == -10.0)
check("power: the speeds are grid setpoints - sent as they are, also above the battery's max (2026.10.27)",
      control.action_power_kw("negative_price_charge", **speeds) == 14.0
      and control.action_power_kw("spike_discharge", **speeds) == -15.0)
check("power: idle and unknown actions are 0", control.action_power_kw("idle", **speeds) == 0.0 and control.action_power_kw("bogus", **speeds) == 0.0)
check("output: W, charge positive", control.command_value("charge", 7.0, "W", "charge_positive", 0) == 7000.0)
check("output: kW, discharge positive", control.command_value("discharge", -10.0, "kW", "discharge_positive", 0) == 10.0)
check("output: idle sends the idle value as-is", control.command_value("idle", 0.0, "W", "discharge_positive", -30) == -30.0)
check("output: no negative zero", str(control.power_to_output(0.0, "kW", "discharge_positive")) == "0.0")
check("readback: output_to_power_w reverses the conversion", control.output_to_power_w(10.0, "kW", "discharge_positive") == -10000.0)
check("readback (v0.3.4): a kW input_number/number reads as W", control.readback_to_watts(7, "kW") == 7000.0)
check("readback (v0.3.4): negative kW (discharging) reads as W", control.readback_to_watts(-10, "kW") == -10000.0)
check("readback (v0.3.4): W stays W", control.readback_to_watts(500, "W") == 500.0)
check("readback (v0.3.4): no unit is taken as W", control.readback_to_watts(500, None) == 500.0)
check("readback (v0.3.4): polarity 'positive = discharge' is flipped", control.readback_to_watts(-7, "kW", "discharge_positive") == 7000.0)
check("readback (v0.3.4): polarity 'positive = charge' is kept", control.readback_to_watts(-7, "kW", "charge_positive") == -7000.0)
check("clamp: inside a number entity's min/max", control.clamp_to_range(20000, -15000, 15000) == 15000)
check("tolerance: half the entity's step", control.write_tolerance(100.0, 10) == 5.0)
check("needs_write: first send", control.needs_write(7000, None, 0, 0.5, None) is True)
check("needs_write: new value", control.needs_write(-10000, 7000, 7000, 0.5, 5) is True)
check("needs_write: entity already has it", control.needs_write(7000, 7000, 7000, 0.5, 5) is False)
check("needs_write: changed by someone else, too soon", control.needs_write(7000, 7000, 0, 0.5, 30) is False)
check("needs_write: changed by someone else, re-send after a minute", control.needs_write(7000, 7000, 0, 0.5, 61) is True)
check("needs_write: script (no readback) only on change", control.needs_write(7000, 7000, None, 1e-6, 999) is False)

# ---------------------------------------------------------------------------
# High discharge plan: a capped evening sale vs. the fallback after the
# overnight low point is compared by revenue, not kWh (v0.2.16). Live dump
# 2026-09-24 15:27: the evening window (18:45, avg 0.267) is capped from
# 18.65 to 18.23 kWh by the 07:00 low point; the fallback (tomorrow 08:00,
# avg 0.210) sells the full 18.65 but earns less - it used to win anyway.
# ---------------------------------------------------------------------------
_d924 = {}
exec('price="""0.176 0.147 0.149 0.15 0.151 0.156 0.152 0.152 0.122 0.126 0.135 0.139 0.151 0.153 0.155 0.153 0.155 0.153 0.154 0.154 0.151 0.155 0.16 0.167 0.155 0.169 0.178 0.192 0.206 0.221 0.227 0.218 0.221 0.214 0.204 0.187 0.194 0.177 0.144 0.129 0.135 0.121 0.106 0.099 0.101 0.098 0.078 0.064 0.054 0.056 0.05 0.052 0.043 0.037 0.037 0.041 0.03 0.035 0.04 0.051 0.043 0.07 0.097 0.11 0.086 0.109 0.132 0.155 0.134 0.163 0.182 0.207 0.177 0.209 0.236 0.262 0.25 0.264 0.268 0.288 0.273 0.266 0.254 0.248 0.24 0.23 0.223 0.21 0.221 0.205 0.201 0.193 0.197 0.189 0.186 0.181 0.197 0.184 0.176 0.171 0.175 0.172 0.171 0.17 0.167 0.166 0.165 0.162 0.164 0.165 0.165 0.164 0.165 0.161 0.16 0.159 0.158 0.16 0.168 0.177 0.167 0.177 0.183 0.193 0.199 0.202 0.204 0.226 0.221 0.222 0.21 0.198 0.23 0.202 0.189 0.158 0.179 0.162 0.148 0.131 0.133 0.119 0.099 0.072 0.083 0.063 0.053 0.047 0.044 0.041 0.031 0.024 0.028 0.04 0.045 0.061 0.044 0.074 0.104 0.122 0.116 0.133 0.153 0.179 0.156 0.19 0.201 0.234 0.201 0.23 0.248 0.283 0.285 0.298 0.308 0.299 0.27 0.255 0.247 0.237 0.244 0.231 0.218 0.203 0.22 0.209 0.202 0.195 0.2 0.189 0.166 0.153"""\nfws="""28.04 29.91 30.36 30.28 28.49 27.59 26.82 26.26 25.7 25.17 24.64 24.12 23.61 23.1 22.56 21.89 21.23 21.82 22.86 24.41 26.91 30.12 33.41 36.07 38.95 41.37 42.79 43.76 42.97 42.23 41.64 41.06 40.53 40.02 39.51 39.03 38.53 38.02 37.48 36.81 36.24 35.73 35.73 36.59 38.23 40.17 42.34 44.56 46.97 48.83 49.53 49.21 48.27 47.6 47.01 46.48 45.97 45.47 44.97 44.48 43.99 43.5 42.97 42.38 41.85 41.42 41.56 42.8 44.79 46.85 48.87 49.8 51.65 53.13 53.45 52.74 51.64 50.86 50.24 49.58 49.03 48.51 48.01 47.49 46.99 46.49 45.96 45.28 44.52 44.32 44.99 46.21 48.2 50.64 51.57 49.46 51.24 52.25 51.52 50.74 49.37 48.8 48.26 47.72 47.17 46.65 46.15 45.66 45.16 44.66 44.14 43.57 42.49 41.81 41.17 40.39 39.64 38.99 38.37 37.59 36.84"""\nusage="""1.567 1.481 2.26 1.184 1.824 0.898 0.775 0.561 0.551 0.538 0.524 0.519 0.514 0.506 0.547 0.667 0.756 0.59 0.704 0.846 0.854 0.783 1.002 1.535 0.915 1.081 1.529 0.959 1.002 0.739 0.589 0.58 0.529 0.516 0.502 0.487 0.499 0.506 0.538 0.669 0.589 0.687 0.723 0.622 0.529 0.732 0.949 1.103 0.644 0.731 1.077 0.81 0.964 0.677 0.59 0.53 0.504 0.498 0.508 0.482 0.492 0.489 0.532 0.593 0.546 1.031 1.257 0.839 0.642 0.899 1.208 2.212 0.821 0.876 1.292 1.115 1.118 0.779 0.621 0.656 0.552 0.52 0.505 0.514 0.502 0.505 0.528 0.677 0.777 0.556 0.547 0.618 0.535 0.679 2.212 5.069 0.742 0.665 1.48 0.94 1.379 0.572 0.541 0.541 0.546 0.522 0.5 0.492 0.495 0.503 0.522 0.568 1.084 0.679 0.636 0.783 0.752 0.642 0.626 0.775 0.751"""\nall_price=[float(x) for x in price.split()]\nforecast=[float(x) for x in fws.split()]\nusage=[float(x) for x in usage.split()]\n', _d924)
plan_0924 = plans.compute_high_discharge_plan(
    None, 61, _d924["forecast"], datetime(2026, 9, 24, 15, 27), 10.0, 33.0, 3.0,
    _d924["usage"], _d924["all_price"], 72, 26.82, False, 0.0,
)
check("capped evening sale wins over a bigger but cheaper morning sale (starts today 18:45)", plan_0924["start_unit"] == 75)
check("the evening block is capped by the overnight low point (18.23 kWh)", plan_0924["block_kwh"] == 18.23)
check("the evening block keeps the battery above the floor after it", plan_0924["low_point_after_sale_kwh"] - plan_0924["block_kwh"] >= 3.0)
check("2026.10.10 (blocks): the remaining 0.42 kWh is sold after the low point (tomorrow), 18.65 kWh in total",
      plan_0924["surplus_kwh"] == 18.65 and not plan_0924["capped_by_low_limit"] and len(plan_0924["blocks"]) == 2
      and plan_0924["blocks"][1]["start_unit"] >= 128 and plan_0924["blocks"][1]["kwh"] == 0.42)

# The fallback still wins when it earns more. Cap every price before
# tomorrow 08:00 at X: the capped evening sale earns 18.23 * X, the full
# 18.65 kWh at tomorrow 08:00 earns 3.922 - so X = 0.214 (3.90) must pick
# tomorrow, X = 0.216 (3.94) must still pick this evening.
def _plan_with_cap(x):
    prices = list(_d924["all_price"])
    for u in range(61, 128):
        prices[u] = min(prices[u], x)
    return plans.compute_high_discharge_plan(
        None, 61, _d924["forecast"], datetime(2026, 9, 24, 15, 27), 10.0, 33.0, 3.0,
        _d924["usage"], prices, 72, 26.82, False, 0.0,
    )


def _blocks_revenue(plan, prices):
    return sum(b["kwh"] * sum(prices[b["start_unit"]:b["end_unit"]]) / (b["end_unit"] - b["start_unit"]) for b in plan["blocks"])


# 2026.10.10 (blocks): no longer either/or - the blocks earn at least what the better single option did
for _x in (0.214, 0.216):
    _px = list(_d924["all_price"])
    for _u in range(61, 128):
        _px[_u] = min(_px[_u], _x)
    _plan_x = _plan_with_cap(_x)
    check(f"blocks earn at least the best single window (prices before tomorrow 08:00 capped at {_x})",
          _plan_x["surplus_kwh"] == 18.65 and _blocks_revenue(_plan_x, _px) >= max(3.922, 18.23 * _x) - 0.01)

# ---------------------------------------------------------------------------
# v0.2.17: Minimum charge target = the smallest amount a charge buys; the
# low charge plan lifts the dip to the low threshold and rounds a smaller
# need UP to the minimum (capped so the later peak stays under the high
# threshold). Selling uses the separate Safety buffer.
# ---------------------------------------------------------------------------
def _small_dip_plan(minimum, high_threshold):
    return plans.compute_low_charge_plan(
        None,
        cur_unit=0,
        forecast_with_spike=[5.0, 4.0, 3.5, 2.5, 2.8, 4.0, 6.0, 8.0],
        now=datetime(2026, 9, 24, 0, 0),
        charge_speed_kw=4.0,
        low_threshold_kwh=3.0,
        minimum_charge_target_kwh=minimum,
        upper_limit_kwh=8.0,  # future peak == upper limit -> no headroom term
        usage=[0.5] * 10,
        all_price=[0.2] * 96,
        planning_horizon_hours=72,
        battery_now_kwh=5.0,
        high_threshold_kwh=high_threshold,
    )


_p_min2 = _small_dip_plan(2.0, 12.0)
check("low charge lifts the dip to the low threshold (deficit 0.5 kWh)", _p_min2["deficit_kwh"] == 0.5)
check("a 0.5 kWh need is rounded up to the 2 kWh minimum charge", _p_min2["target_kwh"] == 2.0 and _p_min2["rounded_up_to_minimum"] is True)
_p_cap = _small_dip_plan(2.0, 9.0)
check("rounding up stops where the later peak would cross the high threshold (9 - 8 = 1 kWh)", _p_cap["target_kwh"] == 1.0)
_p_min0 = _small_dip_plan(0.0, 12.0)
check("no minimum: buys just the deficit", _p_min0["target_kwh"] == 0.5 and _p_min0["rounded_up_to_minimum"] is False)
_p_big = _small_dip_plan(0.3, 12.0)
check("a need above the minimum isn't changed", _p_big["target_kwh"] == 0.5 and _p_big["rounded_up_to_minimum"] is False)

# ---------------------------------------------------------------------------
# v0.2.18: battery_forecast_adjusted draws a running window by what's really
# left (distance to target_energy_kwh), and takes the house use during a
# window into account (the stop is a battery level, the forecast already
# subtracts house use). Live dump 2026-09-24 20:07, mid-sale.
# ---------------------------------------------------------------------------
_f2007 = [18.2, 17.42, 16.86, 16.31, 15.77, 15.25, 14.73, 14.21, 13.71, 13.16, 12.49, 11.81, 12.37, 13.38, 14.92]
_high2007 = {
    "active": True, "surplus_kwh": 16.1, "target_kwh": 16.1, "avg_home_load_kw": 0.735,
    "effective_discharge_per_unit": 2.6837, "start_unit": 77, "end_unit": 83, "units_needed": 6,
    "target_energy_kwh": 13.15, "target_reached": False,
}
_now2007 = datetime(2026, 9, 24, 20, 7)
_adj2007 = plans.compose_forecast_adjusted(
    _f2007, {"active": False}, _high2007, 80, _now2007, battery_now_kwh=18.99
)
# 5.84 kWh left to the target, ~0.40 of it is house use already in the
# forecast -> 5.44 below the 11.81 no-sale low point = 6.37 (was drawn as 3.76).
check("running sale draws only what's left to its target (07:00 low 6.37, not 3.76)", _adj2007[11] == 6.37)
check("running sale's remainder all lands in the current hour", _adj2007[0] == round(18.2 - (5.84 - 0.735 / 4 * 5.84 / 2.6837), 2))
_adj2007_done = plans.compose_forecast_adjusted(
    _f2007, {"active": False}, {**_high2007, "target_reached": True}, 82, _now2007, battery_now_kwh=13.1
)
check("a sale that reached its target draws nothing more", _adj2007_done == _f2007)
# Before the window starts: target_kwh minus the house use while it runs.
_adj_pre = plans.compose_forecast_adjusted(
    [20.0] * 4, {"active": False}, {**_high2007, "start_unit": 81, "end_unit": 87}, 80, datetime(2026, 9, 24, 20, 0),
    battery_now_kwh=29.0,
)
_units = 16.1 / 2.6837
check("a planned sale is drawn as target minus house use during it", _adj_pre[-1] == round(20.0 - (16.1 - 0.735 / 4 * _units), 2))
# Charging mirrors it: house use during the window adds to the lift.
_low_run = {
    "active": True, "target_kwh": 4.0, "avg_home_load_kw": 0.8, "effective_charge_per_unit": 1.8,
    "start_unit": 78, "end_unit": 81, "target_energy_kwh": 9.0, "target_reached": False,
}
_adj_chg = plans.compose_forecast_adjusted(
    [6.0, 5.5, 5.0], _low_run, {"active": False}, 80, datetime(2026, 9, 24, 20, 0), battery_now_kwh=8.1
)
_left = 0.9
check("running charge draws what's left to its target plus house use", _adj_chg[0] == round(6.0 + _left + 0.2 * (_left / 1.8), 2))

# ---------------------------------------------------------------------------
# v0.3.2: a sale triggered by the max-SOC (high) threshold brings the peak
# down to 100% of capacity, not to just under the threshold. Live dump from
# the 15 kWh system (2026-09-25 16:55): peak 16.71 kWh vs a 16.5 kWh (110%)
# threshold used to give a 0.21 kWh sale; now it sells 16.71 - 15 = 1.71.
# ---------------------------------------------------------------------------
_d925 = {}
exec('price="""0.197 0.184 0.176 0.171 0.175 0.172 0.171 0.17 0.167 0.166 0.165 0.162 0.164 0.165 0.165 0.164 0.165 0.161 0.16 0.159 0.158 0.16 0.168 0.177 0.167 0.177 0.183 0.193 0.199 0.202 0.204 0.226 0.221 0.222 0.21 0.198 0.23 0.202 0.189 0.158 0.179 0.162 0.148 0.131 0.133 0.119 0.099 0.072 0.083 0.063 0.053 0.047 0.044 0.041 0.031 0.024 0.028 0.04 0.045 0.061 0.044 0.074 0.104 0.122 0.116 0.133 0.153 0.179 0.156 0.19 0.201 0.234 0.201 0.23 0.248 0.283 0.285 0.298 0.308 0.299 0.27 0.255 0.247 0.237 0.244 0.231 0.218 0.203 0.22 0.209 0.202 0.195 0.2 0.189 0.166 0.153 0.207 0.2 0.195 0.186 0.188 0.185 0.183 0.182 0.182 0.18 0.174 0.168 0.167 0.164 0.164 0.163 0.161 0.162 0.162 0.163 0.16 0.159 0.162 0.166 0.169 0.177 0.182 0.189 0.193 0.195 0.195 0.197 0.211 0.203 0.187 0.166 0.193 0.166 0.139 0.128 0.132 0.121 0.105 0.101 0.078 0.061 0.046 0.054 0.047 0.046 0.039 0.031 0.024 0.016 0.017 0.017 0.01 0.013 0.023 0.031 0.023 0.04 0.072 0.096 0.089 0.12 0.132 0.16 0.153 0.19 0.203 0.2 0.192 0.206 0.221 0.234 0.222 0.23 0.244 0.251 0.239 0.232 0.222 0.212 0.218 0.21 0.206 0.2 0.207 0.201 0.198 0.192 0.195 0.188 0.183 0.178"""\nfws="""13.47 13.04 12.38 11.98 11.64 11.27 11.12 11.03 10.95 10.89 10.8 10.72 10.65 10.58 10.51 10.43 10.32 10.27 10.68 11.22 12.05 12.69 13.35 13.58 13.44 13.09 12.37 12.03 11.72 11.47 11.27 11.13 11.01 10.88 10.76 10.63 10.51 10.4 10.29 10.19 10.37 11.01 11.9 12.99 14.18 15.22 15.97 16.32 16.35 16.11 15.68 15.37 15.14 14.91 14.75 14.62 14.49 14.36 14.23 14.1 13.99 13.88 13.73 13.41 13.31 13.49 13.91 14.46 14.97 15.49 16.05 16.47 16.71 16.18 15.71 15.36 15.05 14.92 14.84 14.75 14.68 14.59 14.5 14.43 14.36 14.3 14.14 13.95 13.96 14.49 15.42 16.52 17.61 18.58 19.29 19.54 19.4 19.16"""\nusage="""0.257 0.484 0.696 0.413 0.337 0.375 0.147 0.091 0.077 0.067 0.087 0.083 0.069 0.07 0.07 0.076 0.169 0.296 0.295 0.571 0.41 0.522 0.236 0.284 0.289 0.422 0.772 0.343 0.314 0.252 0.191 0.14 0.124 0.127 0.12 0.131 0.118 0.111 0.109 0.107 0.134 0.288 0.442 0.395 0.237 0.157 0.128 0.216 0.337 0.513 0.52 0.319 0.228 0.227 0.162 0.129 0.127 0.133 0.132 0.125 0.113 0.109 0.15 0.328 0.157 0.091 0.08 0.095 0.206 0.21 0.122 0.134 0.12 0.699 0.511"""\nall_price=[float(x) for x in price.split()]\nforecast=[float(x) for x in fws.split()]\nusage=[float(x) for x in usage.split()]\n', _d925)
def _sale_925(target, high=16.5):
    return plans.compute_high_discharge_plan(
        None, 67, _d925["forecast"], datetime(2026, 9, 25, 16, 55), 3.0, high, 3.0,
        _d925["usage"], _d925["all_price"], 72, 13.48, False, 0.75, target,
    )


_old925 = _sale_925(None)
_new925 = _sale_925(15.0)
check("without a sale target the old behaviour stays (0.21 kWh down to the threshold)", _old925["surplus_kwh"] == 0.21)
check("a max-SOC-triggered sale brings the peak down to 100% (1.71 kWh)", _new925["surplus_kwh"] == 1.71 and _new925["sale_target_kwh"] == 15.0)
check("the bigger sale takes the evening peak 19:15-20:00", _new925["start_unit"] == 77 and _new925["end_unit"] == 80)
check("its stop target is 1.71 kWh below the battery now", _new925["target_energy_kwh"] == round(13.48 - 1.71, 3))
_below = _sale_925(15.0, high=14.0)
check("with max SOC below 100% the threshold itself stays the target", _below["sale_target_kwh"] == 14.0 and _below["surplus_kwh"] == round(16.71 - 14.0, 3))
_nobreach = _sale_925(15.0, high=17.0)
check("no sale while the peak stays under the threshold, even above 100%", _nobreach["active"] is False)

# ---------------------------------------------------------------------------
# v0.3.5: a statistic/sensor younger than a week - recent-days fallback
# ---------------------------------------------------------------------------
DAY_S = 24 * HOUR_S


def _young_sums(age_hours, per_hour):
    """A cumulative consumption series that starts `age_hours` before now;
    per_hour(epoch) is the usage in the hour starting at epoch. Keys are
    hour-start epochs up to the last complete hour (the current hour has no
    statistic yet)."""
    first = usage_base_epoch - age_hours * HOUR_S
    series, total = {}, 0.0
    for epoch in range(first, usage_base_epoch, HOUR_S):
        total += per_hour(epoch)
        series[epoch] = round(total, 6)
    return {"sensor.new_meter": series}


def _clock_usage(epoch):
    return 0.5 + (epoch // HOUR_S % 24) / 10.0  # 0.5 kWh at 00 UTC .. 2.8 at 23


_f1, _src1 = usage_forecast.compute_usage_forecast_from_consumption_detailed(
    _young_sums(26, _clock_usage), ["sensor.new_meter"], usage_now, 121, 6
)
_h1 = usage_forecast.summarize_usage_history(_src1, 6)
check("young statistic (1 day): every hour is filled in, none at 0 kWh", all(v > 0 for v in _f1))
check("young statistic (1 day): each hour is yesterday's same clock hour", all(
    abs(_f1[h] - _clock_usage(usage_base_epoch + h * HOUR_S)) < 1e-6 for h in range(121)))
check("young statistic (1 day): status Short history, all hours recent days",
      _h1["status"] == "Short history" and _h1["hours_recent_days"] == 121 and _h1["hours_without_history"] == 0)

# 3 days of history with a different level each day -> the 3-day average
def _daily_level(epoch):
    return {0: 1.0, 1: 2.0, 2: 3.0}[(usage_base_epoch - epoch - 1) // DAY_S]


_f3, _src3 = usage_forecast.compute_usage_forecast_from_consumption_detailed(
    _young_sums(3 * 24, _daily_level), ["sensor.new_meter"], usage_now, 24, 6
)
check("young statistic (3 days): each hour averages the days that have data", all(abs(v - 2.0) < 1e-6 for v in _f3[1:]))

# only 3 hours of data -> most hours have nothing at all
_fn, _srcn = usage_forecast.compute_usage_forecast_from_consumption_detailed(
    _young_sums(3, lambda e: 1.0), ["sensor.new_meter"], usage_now, 121, 6
)
_hn = usage_forecast.summarize_usage_history(_srcn, 6)
check("3 hours of data: hours without any history stay at 0 kWh and are counted",
      _hn["status"] == "No history" and _hn["hours_without_history"] > 100 and _fn.count(0.0) == _hn["hours_without_history"])
check("3 hours of data: the hours that do have a sample use it", _hn["hours_recent_days"] >= 1)

# 6 days old: the far hours already have a same-weekday sample, the near ones use recent days
_f6, _src6 = usage_forecast.compute_usage_forecast_from_consumption_detailed(
    _young_sums(6 * 24, _clock_usage), ["sensor.new_meter"], usage_now, 121, 6
)
check("6 days old: near hours use recent days, far hours the same-weekday average",
      _src6[0] == "recent_days" and _src6[23] == "recent_days" and _src6[25] == "weekly" and _src6[120] == "weekly")

# 8 days old: everything on the weekday average -> OK
_f8, _src8 = usage_forecast.compute_usage_forecast_from_consumption_detailed(
    _young_sums(8 * 24, _clock_usage), ["sensor.new_meter"], usage_now, 121, 6
)
_h8 = usage_forecast.summarize_usage_history(_src8, 6)
check("8 days old: every hour uses the same-weekday average, status OK",
      _h8["status"] == "OK" and _h8["hours_weekday_average"] == 121)

# Energy-balance path: one new term (battery meter, 1 day old) next to old grid/solar history
_old = {k: v for k, v in _young_sums(30 * 24, lambda e: 1.0)["sensor.new_meter"].items()}
_bal_sums = {"sensor.grid": _old, "sensor.pv": dict(_old), "sensor.bat_out": _young_sums(26, lambda e: 0.25)["sensor.new_meter"]}
_fb, _srcb = usage_forecast.compute_usage_forecast_detailed(
    _bal_sums, ["sensor.grid"], [], ["sensor.pv"], None, ["sensor.bat_out"], usage_now, 121, 6
)
check("Energy dashboard with one new battery statistic: no longer 0 kWh everywhere",
      all(abs(v - 2.25) < 1e-6 for v in _fb) and set(_srcb) == {"recent_days"})
check("compute_usage_forecast still returns just the list", usage_forecast.compute_usage_forecast(
    _bal_sums, ["sensor.grid"], [], ["sensor.pv"], None, ["sensor.bat_out"], usage_now, 3, 6) == _fb[:3])

# ---------------------------------------------------------------------------
# v0.4.0: grid transport tariff - buy price = price + (tariff x factor)
# ---------------------------------------------------------------------------
from zoneinfo import ZoneInfo  # noqa: E402

AMS = ZoneInfo("Europe/Amsterdam")
_tf = transport.load_factors()
check("transport_factors.json: 12 months x 24 hours", sorted(_tf) == list(range(1, 13)) and all(len(r) == 24 for r in _tf.values()))
check("transport factors: January as in the draft (0.7 / 0.5 / 0.7 / 0.5 / 1.0 16-22h / 0.7)",
      _tf[1] == [0.7] + [0.5] * 6 + [0.7] * 3 + [0.5] * 6 + [1.0] * 7 + [0.7])
check("transport factors: June as in the draft (0.5 / 0.3 / 0.0 10-16h / 0.3 / 0.7)",
      _tf[6] == [0.5] * 3 + [0.3] * 7 + [0.0] * 7 + [0.3] * 2 + [0.7] * 5)
check("transport factors: months 1-3 and 10-12 share the winter row, 4-9 the summer row",
      all(_tf[m] == _tf[1] for m in (2, 3, 10, 11, 12)) and all(_tf[m] == _tf[6] for m in (4, 5, 7, 8, 9)))
try:
    transport.parse_factors({"factors": {"1": [1.0] * 23}})
    _bad = False
except ValueError:
    _bad = True
check("an incomplete factor table is refused", _bad)

check("formula: buy = price + (tariff x factor)",
      transport.compute_buy_prices([0.20, -0.05, 0.10], 0.10, [1.0, 0.0, 0.5]) == [0.3, -0.05, 0.15])
check("formula: no tariff (None or 0) -> the prices themselves",
      transport.compute_buy_prices([0.2, 0.1], None, [1.0, 1.0]) == [0.2, 0.1]
      and transport.compute_buy_prices([0.2, 0.1], 0.0, [1.0, 1.0]) == [0.2, 0.1])

_jan = transport.unit_local_times(datetime(2027, 1, 12, 0, 0, tzinfo=AMS), 192, AMS)
_janf = transport.unit_factors(_jan, _tf)
check("unit 67 (16:45) on a January day uses hour 16 = 1.0, unit 63 (15:45) = 0.5", _janf[67] == 1.0 and _janf[63] == 0.5)
check("tomorrow's units (96+) are tomorrow's hours", _jan[96].day == 13 and _jan[96].hour == 0 and _janf[96] == 0.7)
_mar = transport.unit_local_times(datetime(2027, 3, 31, 0, 0, tzinfo=AMS), 192, AMS)
_marf = transport.unit_factors(_mar, _tf)
check("23:45 on 31 March is still March (1.0 at hour 22, 0.7 at 23); 00:00 is April (0.5)",
      _marf[91] == 1.0 and _marf[95] == 0.7 and _mar[96].month == 4 and _marf[96] == 0.5)
# Summer-time start 28 March 2027: 02:00 doesn't exist, 23-hour day (92 units)
_dst = transport.unit_local_times(datetime(2027, 3, 28, 0, 0, tzinfo=AMS), 96, AMS)
check("summer-time start: unit 8 is 03:00 (02:00 doesn't exist), unit 92 is the next midnight",
      _dst[8].hour == 3 and _dst[92].day == 29 and _dst[92].hour == 0)
# Winter-time start 31 October 2027: 25-hour day (100 units), 02:00 twice
_wt = transport.unit_local_times(datetime(2027, 10, 31, 0, 0, tzinfo=AMS), 104, AMS)
check("winter-time start: 02:00 comes twice, unit 100 is the next midnight",
      _wt[8].hour == 2 and _wt[12].hour == 2 and _wt[100].day == 1 and _wt[100].hour == 0)

# Low charge plan: the raw price is cheapest 16:00-18:00 (winter factor 1.0),
# but with transport 10:00-12:00 (factor 0.5) is cheaper to buy.
_raw = [0.20] * 96 + [0.20] * 96
for _u in range(40, 48):
    _raw[_u] = 0.16  # 10:00-12:00
for _u in range(64, 72):
    _raw[_u] = 0.14  # 16:00-18:00 (cheapest raw)
_buy = transport.compute_buy_prices(_raw, 0.10, _janf)
_low_args = dict(cur_unit=0, forecast_with_spike=[10.0] * 20 + [2.0] * 20, now=datetime(2027, 1, 12, 0, 0),
                 charge_speed_kw=7.0, low_threshold_kwh=3.0, minimum_charge_target_kwh=5.0, upper_limit_kwh=30.0,
                 usage=[1.0] * 121, all_price=_raw, planning_horizon_hours=72, battery_now_kwh=10.0)
_low_raw = plans.compute_low_charge_plan(None, **_low_args)
_low_buy = plans.compute_low_charge_plan(None, **_low_args, buy_price=_buy)
check("low charge plan without transport goes in the cheapest raw price (16:00-18:00)",
      64 <= _low_raw["start_unit"] and _low_raw["end_unit"] <= 72)
check("low charge plan with transport goes in the cheapest BUY price (10:00-12:00) instead",
      40 <= _low_buy["start_unit"] and _low_buy["end_unit"] <= 48)

# Negative price plan: raw price below the threshold, but not once transport is added
_negraw = [0.10] * 40 + [-0.25] * 8 + [0.10] * 48
_negargs = dict(cur_unit=0, now=now_top_of_hour, all_price=_negraw, threshold=-0.20, battery_forecast=[10.0] * 30,
                discharge_speed_kw=10.0, negative_price_charge_speed_kw=15.0, low_threshold_kwh=3.0, high_threshold_kwh=33.0)
check("negative price plan: raw price -0.25 < -0.20 triggers", plans.compute_negative_price_plan(None, **_negargs)["active"] is True)
check("negative price plan: buy price -0.25 + 0.10 = -0.15 doesn't",
      plans.compute_negative_price_plan(None, **_negargs, buy_price=[p + 0.10 for p in _negraw])["active"] is False)

# Spike plan: spread 0.45 > margin 0.40 on raw prices, gone once buying costs +0.10
_spk = [0.10] * 30 + [0.55] * 4 + [0.10] * 62
_spkargs = dict(cur_unit=0, all_price=_spk, battery_forecast=[10.0] * 30, usage=usage_flat, low_threshold_kwh=3.0,
                upper_limit_kwh=30.0, high_threshold_kwh=33.0, spike_margin=0.40, charge_speed_kw=7.0,
                spike_discharge_speed_kw=15.0, neg_plan={"active": False}, minimum_charge_target_kwh=5.0)
check("spike plan: spread on raw prices qualifies", plans.compute_spike_plan(None, **_spkargs)["active"] is True)
check("spike plan: sell max - BUY min (0.55 - 0.20 = 0.35) no longer beats the 0.40 margin",
      plans.compute_spike_plan(None, **_spkargs, buy_price=[p + 0.10 for p in _spk])["active"] is False)
_spk2 = plans.compute_spike_plan(None, **{**_spkargs, "spike_margin": 0.30}, buy_price=[p + 0.10 for p in _spk])
check("spike plan: day_min_price is the buy price, day_max_price the sell price",
      _spk2["active"] and abs(_spk2["day_min_price"] - 0.20) < 1e-9 and _spk2["day_max_price"] == 0.55)
check("spike plan: discharge floor = buy min + margin, window stays on the sell peak",
      abs(_spk2["discharge_price_floor"] - 0.50) < 1e-9 and 30 <= _spk2["discharge_start_unit"] < 34)

# Full-charge balancing: its window follows the buy price
_fc_raw = [0.20] * 40
for _u in range(4, 12):
    _fc_raw[_u] = 0.10
_fc_buy = list(_fc_raw)
for _u in range(4, 12):
    _fc_buy[_u] = 0.40  # expensive to buy there once transport is added
for _u in range(24, 32):
    _fc_buy[_u] = 0.12
_fcargs = dict(prev=None, cur_unit=0, now=now_top_of_hour, interval_days=14.0, time_since_days=20.0, soc_now_percent=20.0,
               max_hold_minutes=120.0, voltage_diff=None, battery_now_kwh=12.0, high_threshold_kwh=15.0, usage=[0.3] * 120,
               charge_speed_kw=10.0, all_price=_fc_raw, battery_forecast=[12.0] * 10, battery_voltage=None, target_voltage=55.2)
_fc1 = plans.compute_full_charge_plan(**_fcargs)
_fc2 = plans.compute_full_charge_plan(**_fcargs, buy_price=_fc_buy)
check("full-charge window without transport: cheapest raw price", 4 <= _fc1["start_unit"] < 12)
check("full-charge window with transport: cheapest buy price", 24 <= _fc2["start_unit"] < 32)

# ---------------------------------------------------------------------------
# v0.4.2: solar deficit / surplus - which minimum SOC applies
# ---------------------------------------------------------------------------
_sm = forecasting.compute_solar_mode
check("solar mode: never runs empty -> surplus", _sm([10.0, 8.0, 5.0, 3.0] + [4.0] * 117, 30.0)["mode"] == "surplus")
check("solar mode: runs empty, never fills -> deficit", _sm([5.0, 3.0, 1.0, -0.5] + [-2.0] * 117, 30.0)["mode"] == "deficit")
_dip = [5.0, 3.0, 1.0, 0.5] + [2.0 + 2 * h for h in range(117)]
check("solar mode: a dip just above 0 followed by a climb past 100% -> surplus (no useless charge)",
      _sm(_dip, 30.0)["mode"] == "surplus" and _sm(_dip, 30.0)["full_hour"] is not None)
_empty_first = [5.0] * 10 + [-1.0] * 20 + [31.0] * 91
check("solar mode: empty before full -> deficit (the nearest breach decides)",
      _sm(_empty_first, 30.0) == {"mode": "deficit", "empty_hour": 10, "full_hour": 30, "held": False})
_full_first = [20.0] * 8 + [31.0] * 32 + [-1.0] * 81
check("solar mode: full before empty -> surplus",
      _sm(_full_first, 30.0) == {"mode": "surplus", "empty_hour": 40, "full_hour": 8, "held": False})
check("solar mode: the whole 121 hours count (empty only in hour 120 -> deficit)",
      _sm([10.0] * 120 + [-0.1], 30.0)["mode"] == "deficit")

# 2026.10.8: between 0% and 100% all along -> the mode stays what it was (0% and 100% are the switch points)
_between = [12.0, 9.0, 6.0, 2.0] + [8.0] * 117
check("solar mode: between 0% and 100% after a deficit -> stays deficit",
      _sm(_between, 30.0, "deficit") == {"mode": "deficit", "empty_hour": None, "full_hour": None, "held": True})
check("solar mode: between 0% and 100% after a surplus -> stays surplus",
      _sm(_between, 30.0, "surplus")["mode"] == "surplus" and _sm(_between, 30.0, "surplus")["held"])
check("solar mode: between 0% and 100% with nothing known yet -> surplus (not held)",
      _sm(_between, 30.0) == {"mode": "surplus", "empty_hour": None, "full_hour": None, "held": False})
check("solar mode: a previous deficit doesn't hold once the forecast fills up first",
      _sm(_full_first, 30.0, "deficit")["mode"] == "surplus")
check("solar mode: a previous surplus doesn't hold once the forecast runs empty first",
      _sm(_empty_first, 30.0, "surplus")["mode"] == "deficit")

# ---------------------------------------------------------------------------
# v0.4.3: charge / discharge efficiency
# ---------------------------------------------------------------------------
_eff_now = datetime(2026, 9, 30, 12, 0, 0)
_ef = forecasting.build_battery_forecast([2.0, -0.5, -0.5], 10.0, _eff_now, charge_efficiency=0.9, discharge_efficiency=0.9)
check("efficiency: 2.0 kWh surplus at 90% puts 1.8 kWh into the battery", _ef[0] == 11.8)
check("efficiency: 0.5 kWh usage at 90% takes 0.56 kWh out of the battery", _ef[1] == round(11.8 - 0.5 / 0.9, 2))
check("efficiency: 100% (the default) changes nothing",
      forecasting.build_battery_forecast([2.0, -0.5], 10.0, _eff_now) == [12.0, 11.5])
_ef_cap = forecasting.build_battery_forecast([12.0, -12.0], 20.0, _eff_now, max_charge_kw=10.0, max_discharge_kw=10.0,
                                             charge_efficiency=0.9, discharge_efficiency=0.9)
check("efficiency: the max charge/discharge caps are on the battery side",
      _ef_cap[0] == 30.0 and _ef_cap[1] == 20.0)

_lowargs_eff = dict(cur_unit=0, forecast_with_spike=[10.0] * 5 + [2.0] * 20, now=now_top_of_hour, charge_speed_kw=7.0,
                    low_threshold_kwh=3.0, minimum_charge_target_kwh=10.0, upper_limit_kwh=30.0, usage=[1.0] * 121,
                    all_price=[0.30] * 40 + [0.10] * 20 + [0.30] * 40, planning_horizon_hours=72, battery_now_kwh=10.0)
_low100 = plans.compute_low_charge_plan(None, **_lowargs_eff)
_low90 = plans.compute_low_charge_plan(None, **_lowargs_eff, charge_efficiency=0.9)
check("efficiency: low charge rate per unit = (charge - house) x 90%",
      abs(_low90["effective_charge_per_unit"] - round((7.0 / 4 - 0.25) * 0.9, 4)) < 1e-9)
check("efficiency: the low charge window gets longer to put the same energy in",
      _low90["units_needed"] > _low100["units_needed"] and _low90["target_kwh"] == _low100["target_kwh"])

_high_eff = dict(cur_unit=0, forecast_with_spike=[20.0] * 5 + [34.0] * 20, now=now_top_of_hour, discharge_speed_kw=10.0,
                 high_threshold_kwh=33.0, low_threshold_kwh=3.0, usage=[1.0] * 121, all_price=[0.20] * 100,
                 planning_horizon_hours=72, battery_now_kwh=20.0, sale_target_kwh=30.0)
_h90 = plans.compute_high_discharge_plan(None, **_high_eff, discharge_efficiency=0.9)
check("efficiency: sale rate per unit = (discharge + house) / 90% on the battery side",
      abs(_h90["effective_discharge_per_unit"] - round((10.0 / 4 + 0.25) / 0.9, 4)) < 1e-9)
_neg90 = plans.compute_negative_price_plan(None, cur_unit=0, now=now_top_of_hour, all_price=[0.1] * 40 + [-0.3] * 8 + [0.1] * 48,
                                           threshold=-0.2, battery_forecast=[10.0] * 30, discharge_speed_kw=10.0,
                                           negative_price_charge_speed_kw=15.0, low_threshold_kwh=3.0, high_threshold_kwh=33.0,
                                           charge_efficiency=0.9, discharge_efficiency=0.9)
check("efficiency: negative price charging at 90% puts 90% into the battery",
      abs(_neg90["raw_potential_kwh"] - round(8 * 15.0 / 4 * 0.9, 2)) < 1e-9)
# Drawing a sale over the forecast: the forecast already took house/0.9 out
_dw = plans._plan_draw_window({"active": True, "start_unit": 8, "end_unit": 12, "target_kwh": 4.0, "avg_home_load_kw": 1.0,
                               "effective_discharge_per_unit": (2.5 + 0.25) / 0.9, "discharge_efficiency": 0.9},
                              0, None, charging=False)
check("efficiency: a sale drawn over the forecast removes only the sale itself (house / 90% is already in it)",
      abs((_dw[1] - _dw[0]) * _dw[2] - (4.0 - 0.25 / 0.9 * (4.0 / ((2.5 + 0.25) / 0.9)))) < 1e-6)

# ---------------------------------------------------------------------------
# v0.4.4: the dashboard cards file is generated from the dashboard examples
# ---------------------------------------------------------------------------
_bspec = importlib.util.spec_from_file_location("build_cards", os.path.join(_REPO_ROOT, "tools", "build_cards.py"))
_bc = importlib.util.module_from_spec(_bspec)
_bspec.loader.exec_module(_bc)
with open(_bc.OUT, encoding="utf-8") as _fh:
    check("frontend/ess-manager-cards.js is up to date with tools/cards_template.js (run tools/build_cards.py)", _fh.read() == _bc.build())

# ---------------------------------------------------------------------------
# v0.5.0: status card data (display.card_plans)
# ---------------------------------------------------------------------------
_cp_now = datetime(2026, 10, 2, 18, 7, 0)
_cur = 18 * 4  # 18:00 unit
_high = {"active": True, "start_unit": _cur - 1, "end_unit": _cur + 6, "target_kwh": 4.8, "target_energy_kwh": 18.6,
         "effective_discharge_per_unit": 0.6875, "target_reached": False}
_neg = {"active": True, "charge_start_unit": _cur + 68, "charge_end_unit": _cur + 80, "achievable_charge_kwh": 7.5,
        "level_at_start_kwh": 22.5, "effective_charge_per_unit": 3.0, "discharge_needed_kwh": 0}
_cp = display.card_plans({"active": False}, _neg, {"active": False}, {"active": False}, _high, _cur, _cp_now, 21.5, 30.0)
check("card plans: Sell = the running high discharge, Buy = the negative price charge",
      _cp["sell"]["source"] == "high_discharge" and _cp["buy"]["source"] == "negative_price")
check("card plans: a running sale's progress is measured on energy (battery 21.5 vs target 18.6 of 4.8 kWh)",
      _cp["sell"]["started"] and _cp["sell"]["remaining_kwh"] == 2.9 and _cp["sell"]["done_kwh"] == 1.9)
check("card plans: target SOC from the target level (18.6 of 30 kWh = 62 %)", _cp["sell"]["target_soc_percent"] == 62.0)
check("card plans: start/stop as times on the 15-minute grid", _cp["sell"]["start"].startswith("2026-10-02T17:45")
      and _cp["sell"]["stop"].startswith("2026-10-02T19:30"))
check("card plans: a planned window hasn't started, nothing done yet",
      _cp["buy"]["started"] is False and _cp["buy"]["done_kwh"] == 0 and _cp["buy"]["target_soc_percent"] == 100.0)
check("card plans: battery-side rate in kWh per hour", _cp["sell"]["rate_kw"] == 2.75 and _cp["buy"]["rate_kw"] == 12.0)
_spk = {"active": True, "charge_start_unit": _cur + 36, "charge_end_unit": _cur + 45, "charge_needed_kwh": 14.2,
        "charge_target_level_kwh": 30.0, "discharge_start_unit": _cur + 98, "discharge_end_unit": _cur + 104,
        "discharge_target_kwh": 12.4, "effective_charge_per_unit": 1.575, "effective_discharge_per_unit": 3.75}
_low = {"active": True, "start_unit": _cur + 30, "end_unit": _cur + 34, "target_kwh": 5.0, "target_energy_kwh": 9.6,
        "effective_charge_per_unit": 1.5}
_cp2 = display.card_plans({"active": False}, {"active": False}, _spk, _low, {"active": False}, _cur, _cp_now, 20.0, 30.0)
check("card plans: an active spike drives both blocks (before a low charge)",
      _cp2["buy"]["source"] == "spike" and _cp2["sell"]["source"] == "spike" and _cp2["sell"]["target_soc_percent"] == 58.7)
_cp3 = display.card_plans({"active": False}, {"active": False}, {"active": False},
                          {**_low, "start_unit": _cur - 4, "target_reached": True}, {"active": False}, _cur, _cp_now, 9.7, 30.0)
check("card plans: a charge whose target is reached is done", _cp3["buy"]["target_reached"] and _cp3["buy"]["remaining_kwh"] == 0
      and _cp3["sell"] is None)

# v0.5.5: a window still ahead gets its target from the expected level at its start
_fc = [round(10 + 0.1 * (i + 1), 3) for i in range(121)]  # rising 0.1 kWh per hour
_high_tmw = {"active": True, "start_unit": 96 + 77, "end_unit": 96 + 79, "target_kwh": 1.6, "target_energy_kwh": 8.4,
             "effective_discharge_per_unit": 0.8, "target_reached": False}
_cp4 = display.card_plans({"active": False}, {"active": False}, {"active": False}, {"active": False}, _high_tmw,
                          _cur, _cp_now, 10.0, 15.0, _fc)
check("card plans: a sale tomorrow 19:15 targets the level expected then minus the sale (12.53 - 1.6), not SOC now minus it",
      abs(_cp4["sell"]["target_level_kwh"] - 10.93) < 0.01 and _cp4["sell"]["target_soc_percent"] == 72.8)
_cp5 = display.card_plans({"active": False}, {"active": False}, {"active": False},
                          {**_low, "start_unit": _cur + 8, "end_unit": _cur + 12}, {"active": False}, _cur, _cp_now, 10.0, 30.0, _fc)
check("card plans: a charge at 20:00 targets the level expected then plus the charge (10.2 + 5.0)",
      abs(_cp5["buy"]["target_level_kwh"] - 15.2) < 0.01)
check("card plans: a running sale keeps its own target level (forecast ignored)",
      display.card_plans({"active": False}, {"active": False}, {"active": False}, {"active": False}, _high, _cur, _cp_now, 21.5, 30.0, _fc)["sell"]["target_level_kwh"] == 18.6)
check("card plans: without a forecast the plan's own target level is used",
      display.card_plans({"active": False}, {"active": False}, {"active": False}, {"active": False}, _high_tmw, _cur, _cp_now, 10.0, 15.0)["sell"]["target_level_kwh"] == 8.4)

# v0.5.11: the full charge plan's balancing wait fills the Buy block
_hold = {"active": True, "phase": "holding", "hold_start": "2026-10-02T17:30:00",
         "hold_start_unit": _cur - 2, "hold_end_unit": _cur + 6}
_bal = {"max_hold_minutes": 120, "voltage_diff_mv": 18.04, "balance_threshold_mv": 10.0,
        "battery_voltage": 55.83, "target_voltage": 56.0}
_cp6 = display.card_plans(_hold, _neg, {"active": False}, {"active": False}, {"active": False}, _cur, _cp_now, 30.0, 30.0,
                          None, _bal)
check("card plans: holding shows in the Buy block (before a negative price charge), phase holding",
      _cp6["buy"]["source"] == "full_charge" and _cp6["buy"]["phase"] == "holding" and _cp6["buy"]["started"])
check("card plans: holding runs from its start to the max hold timeout (17:30 + 120 min)",
      _cp6["buy"]["start"] == "2026-10-02T17:30:00" and _cp6["buy"]["stop"] == "2026-10-02T19:30:00")
check("card plans: holding carries the balance readings",
      _cp6["buy"]["voltage_diff_mv"] == 18.0 and _cp6["buy"]["balance_threshold_mv"] == 10.0
      and _cp6["buy"]["battery_voltage"] == 55.83 and _cp6["buy"]["target_voltage"] == 56.0)
_cp7 = display.card_plans(_hold, {"active": False}, {"active": False}, {"active": False}, {"active": False}, _cur, _cp_now,
                          30.0, 30.0)
check("card plans: holding without readings falls back to the hold units, readings None",
      _cp7["buy"]["stop"].startswith("2026-10-02T19:30") and _cp7["buy"]["voltage_diff_mv"] is None)
_charging = {"active": True, "phase": "charging", "start_unit": _cur - 2, "end_unit": _cur + 6, "target_kwh": 10.0,
             "effective_charge_per_unit": 1.5}
check("card plans: the charging phase is labelled too",
      display.card_plans(_charging, {"active": False}, {"active": False}, {"active": False}, {"active": False}, _cur, _cp_now,
                         22.0, 30.0)["buy"]["phase"] == "charging")

# ---------------------------------------------------------------------------
# v0.5.1: today's measured hours for the battery card (history_today)
# ---------------------------------------------------------------------------
_md_start = datetime(2026, 10, 2, 0, 0, tzinfo=AMS)
_md_now = datetime(2026, 10, 2, 10, 20, tzinfo=AMS)
_md_first = int(_md_start.timestamp()) - 3600


def _md_series(per_hour, skip=()):
    out, total = {}, 0.0
    for k, epoch in enumerate(range(_md_first, int(_md_start.timestamp()) + 10 * 3600, 3600)):
        total += per_hour(k - 1)
        if (k - 1) not in skip:
            out[epoch] = round(total, 6)
    return out


_md_sums = {
    "sensor.grid": _md_series(lambda h: 0.5),
    "sensor.pv": _md_series(lambda h: 2.0 if h in (8, 9) else 0.0, skip=(5,)),
    "sensor.bat_in": _md_series(lambda h: 1.0 if h == 9 else 0.0),
}
_md = usage_forecast.measured_hours(_md_sums, ["sensor.grid"], [], ["sensor.pv"], ["sensor.bat_in"], None, _md_start, _md_now)
check("measured today: one value per complete hour since midnight (00-09 at 10:20)", len(_md["usage"]) == 10 and len(_md["solar"]) == 10)
check("measured today: usage = import + solar - battery charge (09h: 0.5 + 2.0 - 1.0)", _md["usage"][9] == 1.5 and _md["usage"][8] == 2.5)
check("measured today: solar production per hour from its statistic", _md["solar"][8] == 2.0 and _md["solar"][0] == 0.0)
check("measured today: an hour with a missing statistic is None (not 0)", _md["solar"][5] is None and _md["usage"][5] is None
      and _md["solar"][6] is None)
_md_c = usage_forecast.measured_hours(_md_sums, ["sensor.grid"], [], [], None, None, _md_start, _md_now)
check("measured today: a consumption meter alone gives usage, no solar", _md_c["solar"] is None and _md_c["usage"] == [0.5] * 10)

# ---------------------------------------------------------------------------
# v0.5.12: running windows are re-checked after a settings change (replan),
# and the negative price / spike plans only lock the window that's running
# ---------------------------------------------------------------------------
_lkw = dict(forecast_with_spike=no_breach_forecast, now=now_top_of_hour, charge_speed_kw=7.0, low_threshold_kwh=3.0,
            minimum_charge_target_kwh=5.0, upper_limit_kwh=30.0, usage=usage_flat, all_price=all_price,
            planning_horizon_hours=72, battery_now_kwh=10.0)
check("replan: a running low charge is kept without a settings change",
      plans.compute_low_charge_plan(low_plan, cur_unit=low_plan["start_unit"], **_lkw) == low_plan)
check("replan: a running low charge that's no longer needed stops after a settings change",
      plans.compute_low_charge_plan(low_plan, cur_unit=low_plan["start_unit"], replan=True, **_lkw)["active"] is False)
_hkw = dict(forecast_with_spike=[10.0] * 25, now=now_top_of_hour, discharge_speed_kw=10.0, high_threshold_kwh=33.0,
            low_threshold_kwh=3.0, usage=usage_flat, all_price=all_price, planning_horizon_hours=72, battery_now_kwh=10.0)
check("replan: a running high discharge is kept without a settings change",
      plans.compute_high_discharge_plan(high_plan, cur_unit=high_plan["start_unit"], **_hkw) == high_plan)
check("replan: a running high discharge that's no longer needed stops after a settings change",
      plans.compute_high_discharge_plan(high_plan, cur_unit=high_plan["start_unit"], replan=True, **_hkw)["active"] is False)

_nkw = dict(now=now_top_of_hour, all_price=neg_price, threshold=-0.20, discharge_speed_kw=10.0,
            negative_price_charge_speed_kw=15.0, low_threshold_kwh=3.0, high_threshold_kwh=33.0)
_n0 = plans.compute_negative_price_plan(None, cur_unit=0, battery_forecast=[10.0] * 30, **_nkw)
check("negative plan: the running pre-discharge is kept (units 0-2)",
      _n0["discharge_start_unit"] == 0 and _n0["discharge_end_unit"] == 2
      and plans.compute_negative_price_plan(_n0, cur_unit=1, battery_forecast=[6.0] * 30, **_nkw) == _n0)
_n1 = plans.compute_negative_price_plan(_n0, cur_unit=2, battery_forecast=[6.0] * 30, **_nkw)
check("negative plan: between the pre-discharge and the charge it's re-planned on the live level (less room needed: 2.5 kWh)",
      _n1 is not _n0 and _n1["level_at_start_kwh"] == 6.0 and _n1["discharge_needed_kwh"] == 2.5
      and _n1["charge_start_unit"] == 40)
check("negative plan: the running charge is kept",
      plans.compute_negative_price_plan(_n1, cur_unit=41, battery_forecast=[30.0] * 30, **_nkw) == _n1)
check("negative plan: a settings change re-plans even the running charge",
      plans.compute_negative_price_plan(_n1, cur_unit=41, battery_forecast=[30.0] * 30, replan=True, **_nkw) is not _n1)

_skw = dict(all_price=spike_price, usage=usage_flat, low_threshold_kwh=3.0, upper_limit_kwh=30.0, high_threshold_kwh=33.0,
            spike_margin=0.40, charge_speed_kw=7.0, spike_discharge_speed_kw=15.0, neg_plan={"active": False},
            minimum_charge_target_kwh=5.0)
_s0 = plans.compute_spike_plan(None, cur_unit=0, battery_forecast=[10.0] * 30, **_skw)
check("spike plan: the running charge is kept (units 0-14)",
      _s0["charge_end_unit"] == 14 and plans.compute_spike_plan(_s0, cur_unit=5, battery_forecast=[29.0] * 30, **_skw) == _s0)
check("spike plan: the running sale is kept",
      plans.compute_spike_plan(_s0, cur_unit=30, battery_forecast=[5.0] * 30, **_skw) == _s0)
_s1 = plans.compute_spike_plan(_s0, cur_unit=20, battery_forecast=[22.0] * 30, **_skw)
check("spike plan: between charge and sale it's re-planned; 8 kWh short at the peak -> a top-up at 0.10 (<= 0.60 - 0.40)",
      _s1["topup"] and _s1["topup_price_cap"] == 0.2 and _s1["charge_needed_kwh"] == 8.0
      and _s1["charge_start_unit"] == 20 and _s1["charge_end_unit"] > 20 and _s1["discharge_start_unit"] >= 30)
_s2 = plans.compute_spike_plan(_s0, cur_unit=20, battery_forecast=[22.0] * 30,
                               **{**_skw, "all_price": [0.10] * 14 + [0.25] * 16 + [0.60] * 4 + [0.10] * 62})
check("spike plan: no top-up when it wouldn't pay (0.25 > 0.60 - 0.40); the sale is sized on the 22 kWh expected at the peak",
      _s2["topup"] and _s2["charge_needed_kwh"] == 0 and _s2["charge_start_unit"] == _s2["charge_end_unit"]
      and _s2["level_at_peak_kwh"] == 22.0)
_s3 = plans.compute_spike_plan(_s0, cur_unit=20, battery_forecast=[26.0] * 30, **_skw)
check("spike plan: a top-up smaller than the minimum charge target is skipped (4 < 5 kWh)",
      _s3["charge_needed_kwh"] == 0 and _s3["level_at_peak_kwh"] == 26.0)
check("spike plan: before its charge starts it's not a top-up (normal planning)",
      plans.compute_spike_plan(None, cur_unit=0, battery_forecast=[10.0] * 30, **_skw)["topup"] is False)
check("spike plan: a settings change re-plans even the running charge",
      plans.compute_spike_plan(_s0, cur_unit=5, battery_forecast=[29.0] * 30, replan=True, **_skw)["charge_needed_kwh"] == 0)

_fkw = dict(cur_unit=2, now=now_top_of_hour, interval_days=14.0, soc_now_percent=60.0, max_hold_minutes=120.0,
            voltage_diff=None, battery_now_kwh=8.0, high_threshold_kwh=15.0, usage=[0.3] * 120, charge_speed_kw=3.0,
            all_price=[0.10] * 20, battery_forecast=[8.0] * 5, battery_voltage=None, target_voltage=55.2)
check("full charge: a settings change that makes it not due stops a running charge (interval 14 d, 5 d since)",
      plans.compute_full_charge_plan(prev=midway_prev, time_since_days=5.0, replan=True, **_fkw)["active"] is False)
check("full charge: without a settings change a running charge is kept even when not due",
      plans.compute_full_charge_plan(prev=midway_prev, time_since_days=5.0, **_fkw) == midway_prev)
_f2 = plans.compute_full_charge_plan(prev=midway_prev, time_since_days=20.0, replan=True, **_fkw)
check("full charge: still due and the cheapest window is now -> goes straight on charging (no scheduled cycle)",
      _f2["phase"] == "charging" and _f2["start_unit"] == 2)
_hold_prev = {"active": True, "phase": "holding", "hold_start": now_top_of_hour.isoformat(), "hold_start_unit": 0, "hold_end_unit": 8}
check("full charge: a settings change never interrupts the balancing wait",
      plans.compute_full_charge_plan(prev=_hold_prev, time_since_days=20.0, replan=True,
                                     **{**_fkw, "now": now_top_of_hour + timedelta(minutes=30)})["phase"] == "holding")

# ---------------------------------------------------------------------------
# v0.5.13: solar deficit mode - the surplus minimum stays the hard floor,
# the band up to the deficit minimum is not urgent and capped to what fits
# ---------------------------------------------------------------------------
_sd_now = datetime(2026, 10, 6, 20, 10)
_sd_cur = 20 * 4


def _sd_forecast(start, solar):
    level, out = start, []
    for h in range(121):
        t = _sd_now + timedelta(hours=h + 1)
        d = (t.date() - _sd_now.date()).days
        if d >= 4:
            level -= 1.0
        elif 9 <= t.hour < 16:
            level += solar.get(d, 0)
        else:
            level -= 0.15
        out.append(round(level, 2))
    return out


# battery 8 kWh (27 %) under a 9 kWh (30 %) deficit minimum, 1.5 kWh (5 %) surplus minimum;
# tonight it dips to 6.2, day 3 peaks at 28.05 (93.5 %), day 5 runs empty
_sd_fc = _sd_forecast(8.0, {1: 1.6, 2: 1.4, 3: 0.85})
_sd_price = ([0.30] * 96 + [0.15] * 24 + [0.25] * 72) * 3
_sd_kw = dict(now=_sd_now, charge_speed_kw=7.0, low_threshold_kwh=9.0, upper_limit_kwh=30.0, usage=[0.5] * 121,
              all_price=_sd_price, planning_horizon_hours=72, battery_now_kwh=8.0, high_threshold_kwh=33.0)
check("deficit mode scenario: deficit (day 5 empty, day 3 short of full)",
      forecasting.compute_solar_mode(_sd_fc, 30.0)["mode"] == forecasting.SOLAR_MODE_DEFICIT)
_sd_old = plans.compute_low_charge_plan(None, _sd_cur, _sd_fc, minimum_charge_target_kwh=1.0, **_sd_kw)
check("one threshold (no floor): charges the whole 2.8 kWh right away at 0.30",
      _sd_old["target_kwh"] == 2.8 and _sd_old["start_unit"] == _sd_cur)
_sd_new = plans.compute_low_charge_plan(None, _sd_cur, _sd_fc, minimum_charge_target_kwh=1.0, floor_kwh=1.5, **_sd_kw)
check("deficit band: only what fits under 100 % at the day-3 peak (1.95 of 2.8 kWh), capped",
      _sd_new["active"] and _sd_new["target_kwh"] == 1.95 and _sd_new["soft_capped"] and _sd_new["hard_deficit_kwh"] == 0)
check("deficit band: no hurry - charged in tonight's cheap window (0.15 from midnight), before the dip ends at 09:00",
      _sd_new["start_unit"] >= 96 and _sd_price[_sd_new["start_unit"]] == 0.15 and _sd_new["end_unit"] <= 96 + 9 * 4)
_sd_skip = plans.compute_low_charge_plan(None, _sd_cur, _sd_fc, minimum_charge_target_kwh=3.0, floor_kwh=1.5, **_sd_kw)
check("deficit band: less than the minimum charge target fits (1.95 < 3.0) -> no charge now",
      _sd_skip["active"] is False and _sd_skip["soft_skipped"]["fits_kwh"] == 1.95)
_sd_full = [round(v + 1.95, 2) for v in _sd_fc]  # after that charge: peak at exactly 100 %
check("deficit band: once the peak is at 100 % nothing more is charged for it (no repeat charges)",
      plans.compute_low_charge_plan(None, _sd_cur, _sd_full, minimum_charge_target_kwh=1.0, floor_kwh=1.5,
                                    **{**_sd_kw, "battery_now_kwh": 9.95})["active"] is False)
# the dip reaches below the floor: that part is uncapped and urgent
_sd_hard_fc = _sd_forecast(3.0, {1: 1.6, 2: 1.4, 3: 0.85})  # tonight down to 1.2 < 1.5
_sd_hard = plans.compute_low_charge_plan(None, _sd_cur, _sd_hard_fc, minimum_charge_target_kwh=1.0, floor_kwh=1.5,
                                         **{**_sd_kw, "battery_now_kwh": 3.0})
check("below the floor: the hard part (0.3 kWh to 1.5) is always charged, plus what fits of the band",
      _sd_hard["active"] and _sd_hard["hard_deficit_kwh"] == 0.3 and _sd_hard["target_kwh"] >= 0.3)
check("below the floor: deadline = the hour it would cross the floor (not the end of the dip)",
      _sd_hard["breach_unit"] < 96 + 9 * 4 and _sd_hard["end_unit"] <= _sd_hard["breach_unit"] + _sd_hard["units_needed"])
check("surplus mode (no floor): unchanged",
      plans.compute_low_charge_plan(None, _sd_cur, _sd_fc, minimum_charge_target_kwh=1.0, **_sd_kw) == _sd_old)

# ---------------------------------------------------------------------------
# 2026.10.1: the forecast clipped at 100%, and the solar surplus
# ---------------------------------------------------------------------------
_cl, _sp = forecasting.clip_at_capacity([28.0, 31.0, 32.4, 31.0, 29.0, 2.0], 27.0, 30.0)
check("clip at 100 %: never above capacity, the hour it would go over spills the rest",
      _cl[:3] == [28.0, 30.0, 30.0] and _sp[:3] == [0.0, 1.0, 1.4])
check("clip at 100 %: after the peak it drains from 100 % (32.4 -> 31 -> 29 is 30 - 1.4 - 2), not from the running sum",
      _cl[3:5] == [28.6, 26.6] and _sp[3] == 0.0)
check("clip at 100 %: not clipped at the bottom (a level below the threshold / 0 stays)",
      forecasting.clip_at_capacity([1.0, -2.0], 3.0, 30.0)[0] == [1.0, -2.0])
_rs = forecasting.rate_spill([2.0, 6.0, 4.0], datetime(2026, 10, 7, 12, 30), 5.0, 1.0)
check("rate spill: solar surplus above the max charge speed goes to the grid (hour 0 half left)",
      _rs == [0.0, 1.0, 0.0])
check("rate spill: none without a max charge speed", forecasting.rate_spill([9.0], datetime(2026, 10, 7, 12, 0), None) == [0.0])
_ss = forecasting.solar_surplus_windows([0.0, 0.0, 1.0, 1.4, 0.0, 0.0], [0.0, 0.6, 0.0, 0.0, 0.0, 0.3],
                                        datetime(2026, 10, 7, 10, 20))
check("solar surplus: consecutive hours merge into one window, 'full' when the battery is full in any of them",
      len(_ss) == 2 and _ss[0]["start"] == "2026-10-07T11:00:00" and _ss[0]["stop"] == "2026-10-07T14:00:00"
      and _ss[0]["kwh"] == 3.0 and _ss[0]["reason"] == "full")
check("solar surplus: only the charge speed -> reason 'rate'", _ss[1]["reason"] == "rate" and _ss[1]["kwh"] == 0.3)
check("solar surplus: hour 0 starts now; rounding noise isn't a window",
      forecasting.solar_surplus_windows([0.2, 0.01], [0, 0], datetime(2026, 10, 7, 10, 20))
      == [{"start": "2026-10-07T10:20:00", "stop": "2026-10-07T11:00:00", "kwh": 0.2, "reason": "full"}])

# The example from the discussion: the running sum peaks at 108 % (under a 110 % max SOC, so nothing is
# sold) and shows 12 % the next morning; really the battery stops at 100 % and is at 4 %.
_cc_now = datetime(2026, 10, 7, 9, 0)
_cc_fc = [21.0, 24.0, 27.0, 30.0, 32.4, 32.4] + [round(32.4 - 1.2 * (h + 1), 2) for h in range(19)] + [12.0] * 10
_cc_kw = dict(now=_cc_now, charge_speed_kw=7.0, low_threshold_kwh=3.0, minimum_charge_target_kwh=1.0,
              upper_limit_kwh=30.0, usage=[1.2] * 121, all_price=[0.25] * 192, planning_horizon_hours=72,
              battery_now_kwh=18.0, high_threshold_kwh=33.0)
check("charge plan on the unclipped forecast: misses the morning dip (lowest 9.6 kWh > 3)",
      plans.compute_low_charge_plan(None, 36, _cc_fc, **_cc_kw)["active"] is False)
_cc_clip, _ = forecasting.clip_at_capacity(_cc_fc, 18.0, 30.0)
_cc = plans.compute_low_charge_plan(None, 36, _cc_clip, peak_kwh=max(_cc_fc), **_cc_kw)
check("charge plan on the clipped forecast: sees it (100 % minus the drain = 7.2 kWh lower)",
      min(_cc_clip) == 7.2 and min(_cc_fc[:25]) == 9.6)
_cc_deep = _cc_fc[:6] + [round(32.4 - 1.2 * (h + 1), 2) for h in range(24)] + [12.0] * 5  # a longer night
_cc_deep_clip, _ = forecasting.clip_at_capacity(_cc_deep, 18.0, 30.0)
_cc2 = plans.compute_low_charge_plan(None, 36, _cc_deep_clip, peak_kwh=max(_cc_deep), **_cc_kw)
check("charge plan on the clipped forecast: a dip below the threshold after a full day is planned (unclipped: 3.6 > 3)",
      plans.compute_low_charge_plan(None, 36, _cc_deep, **_cc_kw)["active"] is False
      and _cc2["active"] and _cc2["dip_min_kwh"] == 1.2)
check("charge plan: how much fits is still measured on the unclipped peak (no headroom left at 108 %)",
      _cc2["target_kwh"] == 1.8)

# 2026.10.1: the negative price plan on the clipped forecast, never planning above 100 %
_np_now = datetime(2026, 10, 7, 9, 0)
_np_fc = [21.0, 24.0, 27.0, 30.0, 32.4, 32.4] + [round(32.4 - 0.5 * (h + 1), 2) for h in range(30)]  # 108 % peak
_np_price = [0.10] * (9 * 4 + 20 * 4) + [-0.30] * 8 + [0.10] * 80  # tomorrow 05:00-07:00 negative
_np_kw = dict(now=_np_now, all_price=_np_price, threshold=-0.20, discharge_speed_kw=10.0,
              negative_price_charge_speed_kw=15.0, low_threshold_kwh=3.0)
_np_old = plans.compute_negative_price_plan(None, 36, battery_forecast=_np_fc, high_threshold_kwh=33.0, **_np_kw)
_np_clip, _ = forecasting.clip_at_capacity(_np_fc, 18.0, 30.0)
_np_new = plans.compute_negative_price_plan(None, 36, battery_forecast=_np_clip, high_threshold_kwh=min(33.0, 30.0), **_np_kw)
check("negative plan: level at the window start from the clipped forecast (100 % minus the drain, not 108 % minus it)",
      _np_new["level_at_start_kwh"] == round(_np_old["level_at_start_kwh"] - 2.4, 2))
check("negative plan: the room it makes is measured up to 100 %, not up to a 110 % max SOC",
      _np_new["target_after_discharge_kwh"] + _np_new["achievable_charge_kwh"] <= 30.0
      and _np_old["target_after_discharge_kwh"] + _np_old["achievable_charge_kwh"] > 30.0)

# 2026.10.3: Solar export - solar left over now, the battery full later today, and the price now higher
# than every price until then (no planned sale or nearly empty battery needed any more)
_se_kw = dict(setpoint_w=0.0, idle_setpoint_w=0.0, cur_unit=40, full={"active": False}, neg={"active": False},
              spike={"active": False}, low={"active": False, "breach_unit": 999999}, high={"active": False},
              battery_now_kwh=20.0, low_threshold_kwh=3.0, charge_speed_kw=7.0, discharge_speed_kw=10.0)
_se_lower = [0.20] * 40 + [0.30] + [0.25] * 15 + [0.10] * 40  # now 0.30, everything until 14:00 lower
_se_dip_up = [0.20] * 40 + [0.30] + [0.25] * 7 + [0.35] + [0.25] * 7 + [0.10] * 40  # a higher price in between
check("Solar export: price now higher than every price until the battery is full (14:00 today)",
      plans.compute_system_status(all_price=_se_lower, full_unit=56, solar_surplus_now=True, **_se_kw) == "Solar export")
check("Solar export: not when a price before that moment is higher",
      plans.compute_system_status(all_price=_se_dip_up, full_unit=56, solar_surplus_now=True, **_se_kw) == "Standby")
check("Solar export: not when the battery only gets full tomorrow",
      plans.compute_system_status(all_price=_se_lower + [0.1] * 96, full_unit=100, solar_surplus_now=True, **_se_kw) == "Standby")
check("Solar export: not without solar left over right now",
      plans.compute_system_status(all_price=_se_lower, full_unit=56, solar_surplus_now=False, **_se_kw) == "Standby")
check("Solar export: never replaces a running action",
      plans.compute_system_status(all_price=_se_lower, full_unit=56, solar_surplus_now=True,
                                  **{**_se_kw, "low": {"active": True, "start_unit": 39, "end_unit": 42, "breach_unit": 50}})
      == "Start charge")
check("Solar export: steered as of 2026.10.41 (the battery at 1 kW, the rest to the grid)",
      plans.compute_system_status_and_action(all_price=_se_lower, full_unit=56, solar_surplus_now=True, **_se_kw)[1] == "solar_export")
check("Solar export: without the battery's power sensor there's none (2026.10.43: no label-only state) - Standby",
      plans.compute_system_status_and_action(all_price=_se_lower, full_unit=56, solar_surplus_now=True,
                                             solar_export=False, **_se_kw) == ("Standby", "idle"))

# 2026.10.3: live report (15 kWh battery, 09:39, 3.9 kWh, deficit minimum 4.5, surplus 0.75): the battery was
# just under the deficit minimum, the sun lifts it above within the hour - and it started a 6.6 kWh charge
# right away at 0.16 instead of in the cheap 12:00-16:00 window.
_lr_fc = [4, 4.81, 5.77, 6.72, 7.58, 8.15, 8.38, 8.36, 7.93, 6.89, 6.13, 5.62, 5.39, 5.28, 5.18, 5.07, 4.97, 4.87, 4.79,
          4.7, 4.63, 4.41, 4.08, 3.88, 3.81, 3.82, 3.91, 3.96, 4.08, 4.2, 4.26, 4.28, 4.02, 3.31, 2.85, 2.59, 2.3, 2.14,
          2.04, 1.95, 1.87, 1.77, 1.69, 1.61, 1.54, 1.46, 1.38, 1.27, 1.47, 1.96, 2.55, 3.16, 3.82, 4.35, 4.62, 4.66,
          4.47, 3.63, 3.25, 2.9, 2.63, 2.43, 2.28, 2.14, 1.99, 1.85, 1.71, 1.59, 1.47, 1.35, 1.23, 1.19, 1.21, 1.35]
_lr_price = [0.178, 0.152, 0.139, 0.127, 0.139, 0.134, 0.129, 0.118, 0.12, 0.116, 0.114, 0.115, 0.114, 0.111, 0.114,
             0.113, 0.114, 0.112, 0.112, 0.113, 0.118, 0.117, 0.113, 0.121, 0.126, 0.139, 0.151, 0.151, 0.175, 0.174,
             0.179, 0.184, 0.206, 0.201, 0.193, 0.179, 0.192, 0.178, 0.163, 0.156, 0.161, 0.142, 0.129, 0.114, 0.12,
             0.117, 0.106, 0.1, 0.102, 0.09, 0.087, 0.083, 0.091, 0.08, 0.07, 0.063, 0.078, 0.067, 0.07, 0.079, 0.074,
             0.069, 0.078, 0.089, 0.093, 0.103, 0.117, 0.125, 0.113, 0.136, 0.153, 0.171, 0.153, 0.171, 0.184, 0.2,
             0.208, 0.21, 0.211, 0.22, 0.22, 0.22, 0.239, 0.239, 0.21, 0.212, 0.2, 0.186, 0.195, 0.195, 0.197, 0.2,
             0.161, 0.157, 0.154, 0.15]
_lr_now = datetime(2026, 10, 8, 9, 39)
_lr = plans.compute_low_charge_plan(None, 38, _lr_fc, _lr_now, 1.7, 4.5, 1.0, 15.0, [0.15] * 121, _lr_price, 72, 3.9,
                                    high_threshold_kwh=16.5, charge_efficiency=0.9, discharge_efficiency=0.9,
                                    floor_kwh=0.75, peak_kwh=max(_lr_fc))
check("deficit band: a dip that's at its lowest right now (the sun lifts it) doesn't start a charge right away",
      _lr["start_unit"] > 38 and _lr["dip_min_kwh"] == 1.27)
check("deficit band: the next dip's charge goes in the cheap midday window (11:30-16:30, 0.063-0.10)",
      46 <= _lr["start_unit"] and _lr["end_unit"] <= 68 and max(_lr_price[_lr["start_unit"]:_lr["end_unit"]]) <= 0.103)

# 2026.10.3: a charge in a sunny window is drawn as it runs - the grid stops at the target level, the sun counts toward it
_lr_run = {"active": True, "start_unit": 38, "end_unit": 58, "target_kwh": 6.67, "target_energy_kwh": 10.5,
           "avg_home_load_kw": 0.156, "effective_charge_per_unit": 0.3474, "discharge_efficiency": 0.9,
           "grid_rate_per_unit": 0.3825, "target_reached": False}
_lr_adj = plans.compose_forecast_adjusted(_lr_fc, _lr_run, {"active": False}, 38, _lr_now, upper_limit_kwh=15.0,
                                          battery_now_kwh=3.9)
check("forecast: the running charge stops at 10.5 kWh and the sun takes it to ~12.2, not over 15 (no false surplus)",
      abs(max(_lr_adj[:12]) - 12.21) < 0.05 and _lr_adj[3] > 10.5 > _lr_adj[2])
_lr_sale = {"active": True, "start_unit": 40, "end_unit": 44, "target_kwh": 2.0, "target_energy_kwh": 2.0,
            "grid_rate_per_unit": 2.5, "target_reached": False}
_lr_sale_adj = plans.compose_forecast_adjusted([4.0] * 6, {"active": False}, _lr_sale, 40, datetime(2026, 10, 8, 10, 0),
                                               upper_limit_kwh=15.0, battery_now_kwh=4.0)
check("forecast: a running sale stops at its target level", _lr_sale_adj[0] == 2.0 and _lr_sale_adj[5] == 2.0)

# ---------------------------------------------------------------------------
# 2026.10.4: the charge plans know what the grid can really add per quarter
# (the battery's max charge speed minus the sun already charging it)
# ---------------------------------------------------------------------------
_gr_now = datetime(2026, 10, 8, 6, 0)
_gr_net = [round((2.5 if 9 <= (6 + h) % 24 < 16 and h < 24 else 0.0) - 0.4, 2) for h in range(72)]  # 2.5 kW sun, 0.4 kW house
_gr = forecasting.grid_charge_rates(_gr_net, _gr_now, 1.8, 1.8, 192, 0.9, 0.9)
check("charge rates: no sun - the grid charge plus the house it now covers (1.8 x 0.9 - 0.4 x 0.9 + 0.4 / 0.9) / 4",
      abs(_gr[24] - round((1.4 * 0.9 + 0.4 / 0.9) / 4, 4)) < 1e-4)
check("charge rates: the sun alone already fills the 1.8 kW max charge speed - the grid adds nothing", _gr[44] == 0.0)
check("charge rates: before this hour 0", _gr[0] == 0.0 and _gr[23] == 0.0)
check("charge rates: half the sun - the grid fills the rest up to the max charge speed",
      forecasting.grid_charge_rates([1.0], datetime(2026, 10, 8, 12, 0), 1.8, 1.8, 52, 1.0, 1.0)[48] == round(0.8 / 4, 4))

# A 10 kWh battery with a 1.8 kW charger, 2.5 kW sun and 0.4 kW house: the sun fills it today, then two dark days.
# The cheapest hours (0.08) are in the sun, where the grid can't add anything.
_gr_raw = forecasting.build_battery_forecast(_gr_net, 5.5, _gr_now, 1.8, 3.0, 0.9, 0.9)
_gr_fc, _ = forecasting.clip_at_capacity(_gr_raw, 5.5, 10.0)
_gr_price = [0.25] * 36 + [0.20] * 8 + [0.08] * 20 + [0.22] * 32 + [0.18] * 96
_gr_kw = dict(charge_speed_kw=1.8, low_threshold_kwh=3.0, minimum_charge_target_kwh=0.5, upper_limit_kwh=10.0,
              usage=[0.4] * 121, all_price=_gr_price, planning_horizon_hours=48, battery_now_kwh=5.5,
              high_threshold_kwh=11.0, charge_efficiency=0.9, discharge_efficiency=0.9, peak_kwh=max(_gr_raw[:49]))
_gr_old = plans.compute_low_charge_plan(None, 24, _gr_fc, _gr_now, **_gr_kw)
_gr_new = plans.compute_low_charge_plan(None, 24, _gr_fc, _gr_now, charge_rates=_gr, **_gr_kw)
check("charge plan without the rates: a window in the sun, where the grid adds only a fraction",
      _gr_old["start_unit"] < 64 and sum(_gr[_gr_old["start_unit"]:_gr_old["end_unit"]]) < _gr_old["target_kwh"] / 2)
check("charge plan with the rates: a window where the grid really delivers (tonight, after the sun)",
      _gr_new["start_unit"] >= 64 and sum(_gr[_gr_new["start_unit"]:_gr_new["end_unit"]]) >= _gr_new["block_kwh"] - 1e-3)
check("charge plan with the rates (2026.10.6): only what's needed before the last known price now, the rest later",
      _gr_new["planned_kwh"] < _gr_new["target_kwh"] and _gr_new["blocks"][-1]["end_unit"] <= len(_gr_price))
check("charge plan with the rates: never stops above 100 %", _gr_new["target_energy_kwh"] <= 10.0)
check("charge plan with the rates: its per-quarter rates are kept for drawing",
      len(_gr_new["grid_rates"]) == _gr_new["end_unit"] - _gr_new["start_unit"])

_rw = plans._rate_window(1.0, [0.4] * 8 + [0.0] * 8 + [0.4] * 8, [0.30] * 8 + [0.05] * 8 + [0.20] * 8,
                         [0.30] * 8 + [0.05] * 8 + [0.20] * 8, 0, 24, 0.45, 0.9)
check("rate window: quarters the grid can't add anything in don't count toward the amount", _rw == (16, 19))
# sun 09-11 / 15-17 1.2 kW, 11-15 2.5 kW, house 0.4, 1.8 kW charger; 09:00-17:00 cheap (0.10)
_sw_net = [round((2.5 if 11 <= (6 + h) % 24 < 15 else (1.2 if 9 <= (6 + h) % 24 < 11 or 15 <= (6 + h) % 24 < 17 else 0.0))
                 - 0.4, 2) for h in range(48)]
_sw_rates = forecasting.grid_charge_rates(_sw_net, datetime(2026, 10, 8, 6, 0), 1.8, 1.8, 192, 0.9, 0.9)
_sw_price = [0.25] * 36 + [0.10] * 32 + [0.22] * 28 + [0.20] * 96
check("rate window: the sun only makes the cheap window longer - 4 kWh in 09:00-16:45 (through the full-sun hours), "
      "not moved to the pricier night", plans._rate_window(4.0, _sw_rates, _sw_price, _sw_price, 24, 120, 0.45, 0.9) == (36, 67))

# negative price charge in the sun: only what the battery can still take
_nr_kw = dict(now=datetime(2026, 10, 8, 6, 0), all_price=[0.10] * 48 + [-0.30] * 8 + [0.10] * 40, threshold=-0.20,
              battery_forecast=[5.0] * 30, discharge_speed_kw=3.0, negative_price_charge_speed_kw=1.8,
              low_threshold_kwh=1.0, high_threshold_kwh=10.0, charge_efficiency=0.9)
check("negative price plan with the rates: nothing to gain when the sun already fills the max charge speed",
      plans.compute_negative_price_plan(None, 24, charge_rates=[0.0] * 96, **_nr_kw)["raw_potential_kwh"] == 0.0
      and plans.compute_negative_price_plan(None, 24, **_nr_kw)["raw_potential_kwh"] == 3.24)

# 2026.10.4: a dip only in the deficit band charges just what's missing, not up to 100 % at the peak
check("deficit band: just the deficit (4.5 - 1.27 = 3.23 kWh), not filled up to the peak (6.62 would fit)",
      _lr["target_kwh"] == 3.23 and not _lr["rounded_up_to_minimum"])
_lr_small = plans.compute_low_charge_plan(None, 38, [round(v + 2.73, 2) for v in _lr_fc], _lr_now, 1.7, 4.5, 1.0, 15.0,
                                          [0.15] * 121, _lr_price, 72, 6.63, high_threshold_kwh=16.5,
                                          charge_efficiency=0.9, discharge_efficiency=0.9, floor_kwh=0.75,
                                          peak_kwh=max(_lr_fc) + 2.73)
check("deficit band: a small deficit (0.5 kWh) is rounded up to the minimum charge target (1.0), still not filled up",
      _lr_small["target_kwh"] == 1.0 and _lr_small["rounded_up_to_minimum"] and _lr_small["soft_deficit_kwh"] == 0.5)

# 2026.10.4: a charge lifts the dip to the low threshold plus the Safety buffer
_cb = plans.compute_low_charge_plan(None, 38, _lr_fc, _lr_now, 1.7, 4.5, 1.0, 15.0, [0.15] * 121, _lr_price, 72, 3.9,
                                    high_threshold_kwh=16.5, charge_efficiency=0.9, discharge_efficiency=0.9,
                                    floor_kwh=0.75, peak_kwh=max(_lr_fc), charge_buffer_kwh=0.75)
check("charge buffer: the deficit band charges up to the deficit minimum + the Safety buffer (4.5 + 0.75 - 1.27)",
      _cb["target_kwh"] == 3.98)
_cb_low = plans.compute_low_charge_plan(None, 0, synthetic_forecast, now_top_of_hour, 7.0, 3.0, 0.0, 30.0, usage_flat,
                                        all_price, 72, 10.0, charge_buffer_kwh=1.5)
check("charge buffer: a normal low charge too (3.0 + 1.5 - 2.0 = 2.5)", _cb_low["deficit_kwh"] == 2.5)
check("charge buffer: when to charge still follows the threshold itself (a dip to 3.5 with a 3.0 threshold: nothing)",
      plans.compute_low_charge_plan(None, 0, [10.0] * 5 + [3.5] * 20, now_top_of_hour, 7.0, 3.0, 0.0, 30.0, usage_flat,
                                    all_price, 72, 10.0, charge_buffer_kwh=1.5)["active"] is False)

# 2026.10.5: live dump (30 kWh, 14:24, 24.6 kWh, deficit minimum 9 + 3 buffer). Nothing was planned for the dip to
# 5.58 tomorrow night: "only 1.56 kWh fits" - measured on this afternoon's peak (28.44), which a charge after it
# can't touch.
_d30_fc = [25.47,27.17,28.44,28.23,27.7,25.92,25.2,24.5,23.92,23.38,22.85,22.33,21.82,21.31,20.79,20.22,19.63,18.85,18.37,17.99,17.65,17.65,17.55,17.42,16.83,16.48,15.56,14.12,13.35,12.3,11.73,11.22,10.7,10.17,9.68,9.2,8.72,8.24,7.75,7.21,6.65,6.1,5.58,5.78,6.65,8.21,9.91,11.84,13.32,14.9,15.88,15.3,14.72,13.48,12.87,12.26,11.72,11.21,10.7,10.21,9.73,9.23,8.75,8.18,7.65,7.11,6.25,5.76,6.2,7.56,8.93,9.76,9.99,10.98,11.57,10.76,9.88,8.93,8.27,7.47,6.87,6.32,5.81,5.3,4.8,4.31,3.81,3.27,2.64,1.85,1.56,2.04,3.11,4.97,7.27,8.08,6,7.99,9.53,9.33,8.53,7.28,6.66,6.11,5.59,5.04,4.53,4.04,3.54,3.04,2.55,2.02,1.48,0.35,-0.24,-0.37,0.03,0.97,2.2,3.3,4]
_d30_price = [0.178,0.152,0.139,0.127,0.139,0.134,0.129,0.118,0.12,0.116,0.114,0.115,0.114,0.111,0.114,0.113,0.114,0.112,0.112,0.113,0.118,0.117,0.113,0.121,0.126,0.139,0.151,0.151,0.175,0.174,0.179,0.184,0.206,0.201,0.193,0.179,0.192,0.178,0.163,0.156,0.161,0.142,0.129,0.114,0.12,0.117,0.106,0.1,0.102,0.09,0.087,0.083,0.091,0.08,0.07,0.063,0.078,0.067,0.07,0.079,0.074,0.069,0.078,0.089,0.093,0.103,0.117,0.125,0.113,0.136,0.153,0.171,0.153,0.171,0.184,0.2,0.208,0.21,0.211,0.22,0.22,0.22,0.239,0.239,0.21,0.212,0.2,0.186,0.195,0.195,0.197,0.2,0.161,0.157,0.154,0.15,0.138,0.124,0.119,0.117,0.108,0.105,0.1,0.098,0.09,0.083,0.086,0.084,0.088,0.081,0.079,0.077,0.08,0.079,0.081,0.08,0.083,0.084,0.087,0.1,0.099,0.114,0.117,0.128,0.14,0.146,0.148,0.143,0.169,0.158,0.15,0.128,0.14,0.127,0.117,0.089,0.122,0.106,0.092,0.086,0.09,0.084,0.079,0.075,0.066,0.061,0.054,0.051,0.053,0.051,0.048,0.057,0.063,0.064,0.06,0.046,0.038,0.043,0.048,0.049,0.047,0.058,0.062,0.07,0.078,0.085,0.088,0.092,0.104,0.106,0.119,0.121,0.126,0.12,0.118,0.113,0.112,0.103,0.102,0.1,0.099,0.096,0.082,0.067,0.083,0.073,0.078,0.067,0.058,0.048,0.047,0.044]
_d30_net = [1.506,1.699,1.271,-0.211,-0.537,-1.776,-0.724,-0.693,-0.584,-0.542,-0.528,-0.515,-0.512,-0.516,-0.511,-0.573,-0.596,-0.78,-0.476,-0.379,-0.34,-0.002,-0.096,-0.136,-0.584,-0.351,-0.922,-1.435,-0.779,-1.042,-0.578,-0.502,-0.521,-0.532,-0.489,-0.48,-0.482,-0.483,-0.486,-0.544,-0.553,-0.557,-0.512,0.198,0.865,1.559,1.708,1.93,1.475,1.582,0.983,-0.58,-0.586,-1.235,-0.617,-0.608,-0.534,-0.512,-0.509,-0.493,-0.483,-0.494,-0.482,-0.57,-0.534,-0.536,-0.857,-0.496,0.438,1.366,1.371,0.831,0.221,0.992,0.588] + [-0.5]*50
_d30_rates = forecasting.grid_charge_rates(_d30_net, datetime(2026, 10, 8, 14, 24), 3.0, 5.0, 192, 0.9, 0.9)
_d30 = plans.compute_low_charge_plan(None, 57, _d30_fc, datetime(2026, 10, 8, 14, 24), 3.0, 9.0, 2.0, 30.0, [0.6] * 121,
                                     _d30_price, 72, 24.57, high_threshold_kwh=31.5, charge_efficiency=0.9,
                                     discharge_efficiency=0.9, floor_kwh=1.5, peak_kwh=max(_d30_fc[:73]),
                                     charge_rates=_d30_rates, charge_buffer_kwh=3.0)
check("deficit band: an earlier peak (this afternoon) doesn't limit a charge that comes after it - the whole 6.42 kWh",
      _d30["active"] and _d30["target_kwh"] == 6.42 and not _d30["soft_capped"])
check("deficit band: placed after that peak, in tomorrow's cheapest quarters (13:45-16:15, ~0.05)",
      _d30["start_unit"] >= 96 + 52 and _d30["end_unit"] <= 96 + 68
      and max(_d30_price[_d30["start_unit"]:_d30["end_unit"]]) <= 0.064)
check("deficit band: it fits under 100 % at every later peak",
      max(_d30_fc[(_d30["start_unit"] - 56) // 4:73]) + _d30["target_kwh"] <= 30.0)

# ---------------------------------------------------------------------------
# 2026.10.6: each part of a charge before it's needed, in the cheapest quarters, in blocks
# ---------------------------------------------------------------------------
# 18:00, 10 kWh, threshold 9, the battery drains 0.5 kWh an hour for two days; tonight 0.20, tomorrow 11-15 0.05
_tp_now = datetime(2026, 10, 9, 18, 0)
_tp_net = [-0.5] * 72
_tp_fc = forecasting.build_battery_forecast(_tp_net, 10.0, _tp_now, 5.0, 5.0, 1.0, 1.0)
_tp_price = [0.25] * 72 + [0.20] * 24 + [0.25] * 44 + [0.05] * 16 + [0.25] * 36
_tp_rates = forecasting.grid_charge_rates(_tp_net, _tp_now, 3.0, 5.0, 192, 1.0, 1.0)
_tp_kw = dict(high_threshold_kwh=33.0, charge_efficiency=1.0, discharge_efficiency=1.0, charge_rates=_tp_rates)
_tp = plans.compute_low_charge_plan(None, 72, _tp_fc, _tp_now, 3.0, 9.0, 0.5, 30.0, [0.5] * 121, _tp_price, 48, 10.0,
                                    min_charge_units=2, **_tp_kw)
# (as of 2026.10.40 what's needed after the known prices no longer waits for them: it's bought now where
# it fits, in quarters at most the average known price - the 0.05 valley and tonight's 0.20, never 0.25)
check("blocks: the valley (0.05) almost full, the rest tonight (0.20) - nothing at 0.25",
      _tp["start_unit"] == 72 and _tp["block_kwh"] == 12.0 and len(_tp["blocks"]) == 2
      and _tp_price[_tp["blocks"][1]["start_unit"]] == 0.05 and _tp["blocks"][1]["kwh"] == 11.5
      and all(_tp_price[u] < 0.25 for b in _tp["blocks"] for u in range(b["start_unit"], b["end_unit"])))
check("blocks: what's needed after the known prices is bought now where it fits (23.5 kWh in all)",
      _tp["target_kwh"] == 23.5 and _tp["planned_kwh"] == 23.5)
_tp_adj = plans.compose_forecast_adjusted(_tp_fc, _tp, {"active": False}, 72, _tp_now, upper_limit_kwh=30.0,
                                          battery_now_kwh=10.0)
check("blocks: drawn with both blocks - up tonight, down to 13.5 kWh by 11:00, then up again",
      _tp_adj[3] == 20.0 and _tp_adj[16] == 13.5 and _tp_adj[20] == 23.0)
_tp_sum = display.card_plans({"active": False}, {"active": False}, {"active": False}, _tp, {"active": False}, 72,
                             _tp_now, 10.0, 30.0)
check("blocks: the status card shows the first block (12 kWh) and +1 more",
      _tp_sum["buy"]["energy_kwh"] == 12.0 and _tp_sum["buy"]["more_blocks"] == 1
      and _tp_sum["buy"]["blocks"][0]["start"].startswith("2026-10-10T11:00"))
check("blocks: the Charge amount sensor follows the block",
      display.charge_display({"active": False}, {"active": False}, {"active": False}, _tp, 72, _tp_now)[0] == 12.0)

# the minimum charge duration: one cheap quarter in the middle of a dear stretch becomes a block of that length
_md_rates = [0.0] * 8 + [0.5] * 16
_md_price = [0.0] * 8 + [0.30] * 7 + [0.05] + [0.30] * 8
_md1 = plans._schedule_charge([(24, 0.5, True)], _md_rates, _md_price, _md_price, 8, 24, 0.5, 1.0, 1, [], 0, 1e9)
_md4 = plans._schedule_charge([(24, 0.5, True)], _md_rates, _md_price, _md_price, 8, 24, 0.5, 1.0, 4, [], 0, 1e9)
check("minimum duration: 15 min -> just the one cheap quarter", _md1 == [15])
check("minimum duration: 60 min -> a block of 4 quarters around it", len(_md4) == 4 and 15 in _md4
      and _md4 == list(range(_md4[0], _md4[0] + 4)))
check("minimum duration: blocks are trimmed back to what's needed (never below the minimum)",
      plans._schedule_charge([(24, 1.0, True)], _md_rates, _md_price, _md_price, 8, 24, 0.5, 1.0, 2, [], 0, 1e9)
      in ([14, 15], [15, 16]))

# 2026.10.7: a charge buys what's missing up to the low threshold + Safety buffer - no longer filled up to 100%
_nf = plans.compute_low_charge_plan(None, 0, [10.0] * 5 + [2.0] * 20, now_top_of_hour, 7.0, 3.0, 1.0, 30.0, usage_flat,
                                    all_price, 72, 10.0, charge_buffer_kwh=1.5)
check("no fill: just the deficit + buffer (3.0 + 1.5 - 2.0 = 2.5), not up to 100 % at the peak (20 would fit)",
      _nf["target_kwh"] == 2.5)
check("no fill: still rounded up to the minimum charge target",
      plans.compute_low_charge_plan(None, 0, [10.0] * 5 + [2.0] * 20, now_top_of_hour, 7.0, 3.0, 5.0, 30.0, usage_flat,
                                    all_price, 72, 10.0, high_threshold_kwh=33.0, charge_buffer_kwh=1.5)["target_kwh"] == 5.0)

print()

# 2026.10.8: live dump (30 kWh, 18:36, 15.15 kWh, deficit minimum 9 + buffer 3, surplus 1.5): the band dip bottoms
# out at 08:00 (7.21). It planned 3.5 kWh at 01:00 and the last 1.29 kWh at 10:45 - after the lowest point, with
# the battery already climbing on the sun (36%), where it lifts nothing. The band is now in by its lowest point.
_eb_fc = [14.96, 13.92, 13.34, 12.84, 12.32, 11.79, 11.3, 10.82, 10.34, 9.85, 9.37, 8.82, 8.27, 7.71, 7.21, 7.41, 8.27, 9.82, 11.5, 13.38, 14.81, 16.32, 17.22, 16.58, 15.99, 14.75, 14.14, 13.53, 13, 12.48, 11.97, 11.48, 11, 10.5, 10.02, 9.45, 8.92, 8.38, 7.61, 7.37, 7.91, 9.45, 11.25, 12.52, 13.23, 14.87, 16.22, 16.15, 15.37, 14.41, 13.75, 12.95, 12.35, 11.81, 11.29, 10.79, 10.28, 9.79, 9.3, 8.76, 8.13, 7.33, 6.99, 7.49, 8.58, 10.55, 13.13, 14.26, 12.46, 14.49, 15.86, 15.45, 14.63, 13.38, 12.76, 12.21, 11.69, 11.14, 10.63, 10.14]
_eb_price = [0.138, 0.124, 0.119, 0.117, 0.108, 0.105, 0.1, 0.098, 0.09, 0.083, 0.086, 0.084, 0.088, 0.081, 0.079, 0.077, 0.08, 0.079, 0.081, 0.08, 0.083, 0.084, 0.087, 0.1, 0.099, 0.114, 0.117, 0.128, 0.14, 0.146, 0.148, 0.143, 0.169, 0.158, 0.15, 0.128, 0.14, 0.127, 0.117, 0.089, 0.122, 0.106, 0.092, 0.086, 0.09, 0.084, 0.079, 0.075, 0.066, 0.061, 0.054, 0.051, 0.053, 0.051, 0.048, 0.057, 0.063, 0.064, 0.06, 0.046, 0.038, 0.043, 0.048, 0.049, 0.047, 0.058, 0.062, 0.07, 0.078, 0.085, 0.088, 0.092, 0.104, 0.106, 0.119, 0.121, 0.126, 0.12, 0.118, 0.113, 0.112, 0.103, 0.102, 0.1, 0.099, 0.096, 0.082, 0.067, 0.083, 0.073, 0.078, 0.067, 0.058, 0.048, 0.047, 0.044, 0.01, 0.02, 0.019, 0.014, 0.014, 0.011, 0.015, 0.017, 0.014, 0.013, 0.014, 0.018, 0.016, 0.015, 0.015, 0.018, 0.014, 0.016, 0.015, 0.017, 0.013, 0.013, 0.014, 0.017, 0.018, 0.025, 0.028, 0.027, 0.047, 0.048, 0.048, 0.044, 0.057, 0.06, 0.058, 0.053, 0.057, 0.048, 0.046, 0.036, 0.035, 0.033, 0.021, 0.011, 0.015, 0.007, 0.003, 0.004, -0.003, -0.004, -0.005, -0.004, -0.0, -0.0, -0.001, -0.002, -0.004, -0.003, -0.003, -0.003, 0.002, 0.002, 0.002, 0.002, 0.002, 0.002, 0.021, 0.034, 0.031, 0.065, 0.109, 0.128, 0.115, 0.126, 0.139, 0.176, 0.171, 0.168, 0.166, 0.169, 0.153, 0.147, 0.144, 0.139, 0.133, 0.128, 0.127, 0.121, 0.127, 0.123, 0.129, 0.134, 0.118, 0.119, 0.121, 0.116]
_eb_usage = [0.834, 1.042, 0.578, 0.502, 0.521, 0.532, 0.489, 0.48, 0.482, 0.483, 0.486, 0.544, 0.553, 0.557, 0.667, 0.636, 0.65, 0.582, 0.847, 0.838, 1.201, 0.763, 0.8, 1.322, 0.685, 1.235, 0.617, 0.608, 0.534, 0.512, 0.509, 0.493, 0.483, 0.494, 0.482, 0.57, 0.534, 0.536, 0.987, 1.221, 1.089, 0.784, 0.953, 1.637, 2.045, 0.821, 0.756, 1.32, 0.957, 0.954, 0.659, 0.801, 0.601, 0.545, 0.516, 0.502, 0.509, 0.489, 0.493, 0.541, 0.63, 0.795, 0.523, 0.51, 0.606, 0.581, 0.579, 2.245, 5.007, 0.649, 0.715, 1.432, 0.898, 1.246, 0.621, 0.548, 0.521, 0.557, 0.51, 0.488]
_eb_rates = [0.0] * 72 + [1.75] * 120
_eb = plans.compute_low_charge_plan(None, 74, _eb_fc, datetime(2026, 10, 9, 18, 36), 7.0, 9.0, 1.0, 30.0, _eb_usage,
                                    _eb_price, 72, 15.15, high_threshold_kwh=31.5, floor_kwh=1.5,
                                    peak_kwh=max(_eb_fc[:73]), charge_rates=_eb_rates, charge_buffer_kwh=3.0)
check("band dip: all of it bought before the lowest point (08:00-09:00), none after",
      _eb["active"] and _eb["dip_min_kwh"] == 7.21 and _eb["breach_unit"] == 132
      and all(b["end_unit"] <= 132 for b in _eb["blocks"]) and round(sum(b["kwh"] for b in _eb["blocks"]), 2) == 5.01
      # (as of 2026.10.19 for the lowest point of the horizon: 9 + 3 - 6.99 two nights later, bought in the
      # cheap night before this dip because it's cheapest and fits)
      and _eb["lowest_kwh"] == 6.99 and _eb["horizon_target_kwh"] == 5.01)
check("band dip: in the cheap night (0.01-0.02), not at 10:45",
      all(max(_eb_price[b["start_unit"]:b["end_unit"]]) <= 0.02 for b in _eb["blocks"]))


# 2026.10.10: a sale before an overflow has to beat the overflow's own price. Live dump (30 kWh, max SOC 110%,
# 14:40): it planned 3.72 kWh at 16:30-17:00 (0.119/0.149) because the forecast passes 110% at 17:00, while the
# overflow it prevents would go to the grid at ~0.126 anyway and the price kept rising (0.24 tonight, 0.288
# tomorrow 08:00). Now the overflow goes to the grid and the rest (1.82 kWh) is sold before tomorrow's overflow.
_ov_fc = [28.4, 30.13, 31.61, 31.9, 31.4, 30.44, 29.78, 28.98, 28.38, 27.84, 27.32, 26.82, 26.31, 25.82, 25.33, 24.79, 24.16, 23.36, 23.2, 23.84, 24.94, 26.88, 29.41, 30.54, 28.82, 31.24, 33.33, 33.72, 33.12, 31.88, 31.26, 30.71, 30.19, 29.63, 29.12, 28.63, 28.14, 27.64, 27.15, 26.62, 26.07, 24.94, 24.36, 24.18, 24.35, 24.76, 25.18, 25.73, 26.22, 26.46, 26.17, 24.29, 23.38, 21.99, 21.01, 20.46, 19.92, 19.4, 18.89, 18.39, 17.89, 17.39, 16.89, 16.35, 15.79, 14.82, 14.41, 14.59, 15.38, 17.03, 19.22, 21.47, 22.69]
_ov_price = [0.142, 0.118, 0.104, 0.097, 0.112, 0.106, 0.105, 0.098, 0.105, 0.099, 0.101, 0.099, 0.098, 0.1, 0.103, 0.1, 0.102, 0.103, 0.104, 0.105, 0.104, 0.1, 0.102, 0.104, 0.099, 0.103, 0.107, 0.114, 0.125, 0.129, 0.123, 0.127, 0.14, 0.141, 0.144, 0.139, 0.136, 0.129, 0.117, 0.106, 0.112, 0.095, 0.076, 0.052, 0.045, 0.029, 0.025, 0.034, 0.025, 0.026, 0.023, 0.018, 0.016, 0.014, 0.012, 0.017, 0.019, 0.025, 0.035, 0.047, 0.04, 0.057, 0.075, 0.098, 0.094, 0.106, 0.119, 0.149, 0.15, 0.19, 0.216, 0.232, 0.217, 0.228, 0.229, 0.238, 0.224, 0.234, 0.24, 0.242, 0.241, 0.235, 0.233, 0.226, 0.226, 0.215, 0.212, 0.206, 0.206, 0.203, 0.201, 0.19, 0.199, 0.189, 0.182, 0.166, 0.18, 0.179, 0.178, 0.176, 0.175, 0.17, 0.172, 0.172, 0.174, 0.17, 0.165, 0.163, 0.166, 0.166, 0.165, 0.167, 0.164, 0.163, 0.165, 0.171, 0.166, 0.171, 0.178, 0.198, 0.195, 0.215, 0.227, 0.241, 0.24, 0.257, 0.263, 0.269, 0.288, 0.276, 0.254, 0.236, 0.263, 0.227, 0.21, 0.187, 0.211, 0.194, 0.186, 0.175, 0.183, 0.171, 0.164, 0.161, 0.156, 0.154, 0.15, 0.146, 0.146, 0.142, 0.142, 0.139, 0.14, 0.143, 0.15, 0.153, 0.151, 0.155, 0.161, 0.165, 0.155, 0.171, 0.192, 0.208, 0.187, 0.223, 0.248, 0.268, 0.259, 0.26, 0.277, 0.291, 0.284, 0.282, 0.28, 0.272, 0.273, 0.257, 0.247, 0.225, 0.217, 0.205, 0.193, 0.184, 0.196, 0.188, 0.189, 0.177, 0.182, 0.178, 0.177, 0.173]
_ov_usage = [2.045, 0.821, 0.756, 1.32, 0.957, 0.954, 0.659, 0.801, 0.601, 0.545, 0.516, 0.502, 0.509, 0.489, 0.493, 0.541, 0.63, 0.795, 0.523, 0.51, 0.606, 0.581, 0.579, 2.245, 5.007, 0.649, 0.715, 1.432, 0.898, 1.246, 0.621, 0.548, 0.521, 0.557, 0.51, 0.488, 0.496, 0.497, 0.495, 0.526, 0.548, 1.13, 0.663, 0.627, 0.786, 0.766, 0.66, 0.658, 0.818, 0.72, 0.881, 2.099, 0.957, 1.387, 0.98, 0.549, 0.541, 0.52, 0.508, 0.501, 0.505, 0.497, 0.5, 0.543, 0.558, 0.968, 0.526, 0.59, 0.766, 0.646, 0.666, 0.879, 1.597]
_ov_kw = dict(safety_buffer_kwh=3.0, sale_target_kwh=30.0)
_ov_old = plans.compute_high_discharge_plan(None, 58, _ov_fc, datetime(2026, 10, 11, 14, 40), 10.0, 31.5, 1.5, _ov_usage,
                                            _ov_price, 72, 28.14, **_ov_kw)
_ov = plans.compute_high_discharge_plan(None, 58, _ov_fc, datetime(2026, 10, 11, 14, 40), 10.0, 31.5, 1.5, _ov_usage,
                                        _ov_price, 72, 28.14, capacity_kwh=30.0, **_ov_kw)
check("overflow: without the capacity it still sells before the first overflow (16:30, 3.72 kWh)",
      _ov_old["start_unit"] == 66 and _ov_old["surplus_kwh"] == 3.72 and "overflow_to_grid" not in _ov_old)
check("overflow: today's overflow (15:00-18:00, 1.9 kWh at ~0.126) goes to the grid - a sale at ~0.134 isn't worth it",
      len(_ov["overflow_to_grid"]) == 1 and _ov["overflow_to_grid"][0]["start_unit"] == 60
      and _ov["overflow_to_grid"][0]["end_unit"] == 72 and _ov["overflow_to_grid"][0]["kwh"] == 1.9
      and abs(_ov["overflow_to_grid"][0]["price"] - 0.1258) < 0.0005)
check("overflow: the rest (tomorrow's peak minus what went to the grid) is sold before tomorrow's overflow, at its best price",
      _ov["active"] and _ov["surplus_kwh"] == 1.82 and _ov["breach_unit"] == 168 and _ov["start_unit"] >= 72
      and _ov_price[_ov["start_unit"]] == max(_ov_price[72:168]))
check("overflow: the deferred sale keeps the safety floor (low point after it above 4.5)",
      _ov["low_point_after_sale_kwh"] > _ov["sale_floor_kwh"] == 4.5)

# the classic case stays: an expensive morning before a cheap midday overflow -> sell in the morning
_mo_fc = [25.0, 26.0, 27.5, 29.5, 31.0, 32.5, 33.0, 32.0, 30.5, 29.0] + [28.0 - 0.5 * h for h in range(40)]
_mo_price = [0.10] * 24 + [0.30] * 8 + [0.05] * 32 + [0.20] * 32 + [0.10] * 96
_mo = plans.compute_high_discharge_plan(None, 24, _mo_fc, datetime(2026, 10, 12, 6, 0), 10.0, 31.5, 1.5, [0.5] * 50,
                                        _mo_price, 48, 25.0, safety_buffer_kwh=3.0, sale_target_kwh=30.0, capacity_kwh=30.0)
check("overflow: a sale at 0.30 before a midday overflow at 0.05 still happens before the overflow",
      _mo["active"] and _mo["start_unit"] < _mo["breach_unit"] and _mo_price[_mo["start_unit"]] == 0.30
      and "overflow_to_grid" not in _mo)
# overflow hours without known prices: can't compare, so the sale stays before the first overflow
_mo2 = plans.compute_high_discharge_plan(None, 24, _mo_fc, datetime(2026, 10, 12, 6, 0), 10.0, 31.5, 1.5, [0.5] * 50,
                                         [0.05] * 34, 48, 25.0, safety_buffer_kwh=3.0, sale_target_kwh=30.0, capacity_kwh=30.0)
check("overflow: overflow prices not known yet -> sale before the first overflow, as before",
      _mo2["active"] and "overflow_to_grid" not in _mo2)


# 2026.10.10: a sale in blocks is shown and drawn like a charge in blocks
_sb_now = datetime(2026, 9, 24, 15, 27)
_sb_cards = display.card_plans({}, {}, {}, {}, plan_0924, 61, _sb_now, 26.82, 30.0, forecast=_d924["forecast"])
check("sale blocks: the Sell side shows the first block's amount and '+1' for the block after it",
      _sb_cards["sell"]["energy_kwh"] == 18.23 and _sb_cards["sell"]["more_blocks"] == 1
      and _sb_cards["sell"]["blocks"][0]["energy_kwh"] == 0.42)
check("sale blocks: the discharge sensors show the first block",
      display.discharge_display({}, {}, plan_0924, 61, _sb_now)[0] == 18.23)
_sb_adj = plans.compose_forecast_adjusted(_d924["forecast"], {"active": False}, plan_0924, 61, _sb_now,
                                          battery_now_kwh=26.82)
_sb_drop = [round(a - b, 2) for a, b in zip(_d924["forecast"], _sb_adj)]
check("sale blocks: both blocks are drawn (the drop grows after the second one and never exceeds the 18.65 kWh)",
      _sb_drop[10] > 10 and _sb_drop[-1] > _sb_drop[16] and max(_sb_drop) <= 18.65 + 0.01)


# ---------------------------------------------------------------------------
# 2026.10.11: electric car sessions (ev.py)
# ---------------------------------------------------------------------------
from zoneinfo import ZoneInfo as _ZI
_tz = _ZI("Europe/Amsterdam")
_mon = datetime(2026, 10, 12, tzinfo=_tz)  # a Monday
_evh: dict = {}
_sur: dict = {}
def _put(day, hour, values, surplus=None):
    e0 = int(datetime.combine(day.date(), datetime.min.time().replace(hour=hour), tzinfo=_tz).timestamp())
    for i, v in enumerate(values):
        _evh[e0 + i * 3600] = v
        if surplus is not None:
            _sur[e0 + i * 3600] = surplus[i]
for _w in range(1, 7):
    _past = _mon - timedelta(weeks=_w)
    for _h in range(24):  # data exists every hour (0 when not charging)
        _evh.setdefault(int(datetime.combine(_past.date(), datetime.min.time().replace(hour=_h), tzinfo=_tz).timestamp()), 0.0)
    if _w in (1, 2, 3, 5):
        _put(_past, 18, [3.0, 3.6, 3.6])          # Monday evening, 10.2 kWh
    if _w == 4:
        _put(_past, 19, [3.6, 3.6, 1.0])          # same group, an hour later
    if _w in (2, 6):
        _put(_past + timedelta(days=1), 20, [3.6, 3.6])   # Tuesday: only 2 of 6 weeks
    _put(_past + timedelta(days=2), 11, [2.0, 3.0, 2.5], surplus=[2.5, 3.5, 3.0]) if _w <= 4 else None  # Wednesday solar
_days = [_mon + timedelta(days=i) for i in range(5)]
_pred = ev.detect_sessions(_evh, _sur, _days, 6, 3, 6, 16, _tz)
_by_day = {s["key"][:10]: s for s in _pred}
check("ev: Monday evening predicted (5 of 6 weeks, start 18:00, 9.8 kWh average: 4x 10.2 + 8.2)",
      "2026-10-12" in _by_day and _by_day["2026-10-12"]["key"] == "2026-10-12T18"
      and abs(_by_day["2026-10-12"]["kwh"] - 9.8) < 0.01 and _by_day["2026-10-12"]["mode"] == "fixed")
check("ev: the charging current comes from the typical full hour (3.6 kWh in an hour on 3 phases -> 5 A, at least the min 6 A)",
      _by_day["2026-10-12"]["current_a"] == 6)
check("ev: Tuesday (2 of 6 weeks, not more than half) is not predicted", "2026-10-13" not in _by_day)
check("ev: Wednesday's sessions that fit in the solar surplus become a solar session",
      _by_day["2026-10-14"]["mode"] == "solar" and _by_day["2026-10-14"]["solar_history"] is True
      and _by_day["2026-10-14"]["key"] == "2026-10-14T11")
check("ev: no prediction without history", ev.detect_sessions({}, None, _days, 6, 3, 6, 16, _tz) == [])

check("ev: power from current - 16 A on 3 phases is 11.04 kW, 6 A on 1 phase 1.38 kW",
      ev.power_kw(16, 3) == 11.04 and ev.power_kw(6, 1) == 1.38)

# a car with a battery: the session in %, the start SOC worked back from the target
_car = {"id": "c1", "name": "Gezinsauto", "capacity_kwh": 60, "target_soc": 80, "efficiency": 100}
_s = ev.apply_car({"id": "x", "start": 0, "kwh": 10.2}, _car)
check("ev: 10.2 kWh on a 60 kWh car with target 80% starts at 63%", _s["start_soc"] == 63 and _s["target_soc"] == 80)
_s2 = ev.apply_car({"id": "x", "start": 0, "kwh": 10.2, "start_soc": 30, "target_soc": 80}, _car)
check("ev: a lower start SOC makes the session bigger (30% -> 80% = 30 kWh)", _s2["kwh"] == 30.0)

_now = int(datetime(2026, 10, 12, 14, 20, tzinfo=_tz).timestamp())
_lst = ev.build_sessions(_pred, {"h:2026-10-12T18": {"current_a": 16, "enabled": True}},
                         [{"id": "m1", "start": int(datetime(2026, 10, 13, 9, tzinfo=_tz).timestamp()), "kwh": 5.0,
                           "mode": "fixed", "current_a": 10, "car": None, "enabled": False}],
                         [_car], _now, _now + 5 * 86400)
check("ev: an override marks the session 'edited', a manual one 'manual', sorted by start",
      [s["label"] for s in _lst] == ["edited", "manual", "history"] and _lst[0]["current_a"] == 16)
check("ev: with one car every session is that car's (in %)", all(s["car"] == "c1" and s["start_soc"] is not None for s in _lst))
_lst2 = ev.build_sessions(_pred, {}, [], [_car, {"id": "c2", "name": "Werkauto", "capacity_kwh": 52, "target_soc": 90, "efficiency": 100}],
                          _now, _now + 5 * 86400)
check("ev: with two cars a historical session has no car (kWh only)", all(s["car"] is None and s["start_soc"] is None for s in _lst2))
_late = int(datetime(2026, 10, 12, 20, 30, tzinfo=_tz).timestamp())
check("ev: a session more than two hours past its start without charging is gone",
      not any(s["key"] == "2026-10-12T18" for s in ev.build_sessions(_pred, {}, [], [], _late, _late + 86400)))
check("ev: ...unless it's running",
      any(s.get("key") == "2026-10-12T18" and s["running"]
          for s in ev.build_sessions(_pred, {}, [], [], _late, _late + 86400, running_id="h:2026-10-12T18")))

# profiles: fixed 16 A / 3 phases = 11.04 kW, 20 kWh from 18:00 -> done at 19:48:42
_h0 = int(datetime(2026, 10, 12, 14, tzinfo=_tz).timestamp())
_fixed = {"id": "f", "start": int(datetime(2026, 10, 12, 18, tzinfo=_tz).timestamp()), "kwh": 20.0, "mode": "fixed", "current_a": 16}
_prof, _info = ev.session_profile(_fixed, _now, _h0, 24, [0.0] * 24, 3, 6, 16, _h0 + 10 * 3600)
check("ev: fixed session 11.04 kW from 18:00: 11.04 kWh at 18:00, the rest at 19:00, done 19:48",
      _prof[4] == 11.04 and abs(_prof[5] - 8.96) < 0.001 and sum(_prof) == 20.0
      and datetime.fromtimestamp(_info["end"], _tz).strftime("%H:%M") == "19:48" and _info["warning"] is None)
# solar: surplus per hour 2 / 5 / 8 / 3 kWh from 11:00; min 6 A on 3 phases = 4.14 kW, so the 2 and 3 don't start it
_sol = {"id": "s", "start": int(datetime(2026, 10, 12, 11, tzinfo=_tz).timestamp()), "kwh": 10.0, "mode": "solar", "current_a": 16}
_h11 = int(datetime(2026, 10, 12, 11, tzinfo=_tz).timestamp())
_net = [2.0, 5.0, 8.0, 3.0] + [0.0] * 20
_ps, _is = ev.session_profile(_sol, _h11, _h11, 24, _net, 3, 6, 16, _h11 + 13 * 3600)
check("ev: solar session takes only the surplus above the min current: 0, 5, 5 (of 8), done 13:37",
      _ps[:4] == [0.0, 5.0, 5.0, 0.0] and datetime.fromtimestamp(_is["end"], _tz).strftime("%H:%M") == "13:37")
_ps2, _is2 = ev.session_profile({**_sol, "kwh": 20.0}, _h11, _h11, 24, _net, 3, 6, 16, _h11 + 13 * 3600)
check("ev: not enough surplus that day -> 'short', charged 13 kWh, no end", _is2["warning"] == "short" and _is2["kwh"] == 13.0 and _is2["end"] is None)
_ps3, _is3 = ev.session_profile(_sol, _h11, _h11, 24, [1.0] * 24, 3, 6, 16, _h11 + 13 * 3600)
check("ev: no surplus above the min current that day -> 'no_surplus'", _is3["warning"] == "no_surplus" and sum(_ps3) == 0)
# a running session: what's already delivered counts, hour 0 is a full-hour value
_run = {**_fixed, "start": _h0}
_pr, _ir = ev.session_profile(_run, _now, _h0, 24, [0.0] * 24, 3, 6, 16, _h0 + 10 * 3600, delivered_kwh=15.0)
check("ev: running session: 5 kWh left, in the current hour (scaled to a full-hour value: 5 / (40/60))",
      abs(_pr[0] - 7.5) < 0.001 and sum(_pr[1:]) == 0)
_tot, _sess = ev.ev_forecast([_fixed, {**_sol, "enabled": False}], _now, _h0, 24, [0.0] * 24, 3, 6, 16, _tz)
check("ev: a switched-off session doesn't count in the forecast, but still gets its info",
      abs(sum(_tot) - 20.0) < 0.001 and len(_sess) == 2 and _sess[1]["warning"] == "no_surplus")

# the house usage forecast leaves the car's history out (always, also with
# prediction off); a charger younger than the history counts as 0
def _ev_sums(age_hours, per_hour):
    first = usage_base_epoch - age_hours * HOUR_S
    series, total = {}, 0.0
    for epoch in range(first, usage_base_epoch, HOUR_S):
        total += per_hour(epoch)
        series[epoch] = round(total, 6)
    return series

# the meter includes the car: 1 kWh house every hour, plus 4 kWh car at 17 UTC
_sums_ev = {
    "sensor.new_meter": _ev_sums(24 * 7 * 6 + 2, lambda e: 1.0 + (4.0 if (e // HOUR_S) % 24 == 17 else 0.0)),
    "sensor.ev": _ev_sums(24 * 7 * 6 + 2, lambda e: 4.0 if (e // HOUR_S) % 24 == 17 else 0.0),
}
_fe, _ = usage_forecast.compute_usage_forecast_from_consumption_detailed(
    _sums_ev, ["sensor.new_meter"], usage_now, 48, 6, subtract_entities=["sensor.ev"])
_fw, _ = usage_forecast.compute_usage_forecast_from_consumption_detailed(
    _sums_ev, ["sensor.new_meter"], usage_now, 48, 6)
check("usage: the car's history is taken out of the house usage forecast (1 kWh every hour, also at 17 UTC)",
      all(abs(v - 1.0) < 1e-6 for v in _fe) and max(_fw) > 4.9)
_young_ev = {**_sums_ev, "sensor.ev": _ev_sums(30, lambda e: 4.0 if (e // HOUR_S) % 24 == 17 else 0.0)}
_fy, _ = usage_forecast.compute_usage_forecast_from_consumption_detailed(
    _young_ev, ["sensor.new_meter"], usage_now, 48, 6, subtract_entities=["sensor.ev"])
check("usage: a charger younger than the history counts as 0 there, never below 0",
      min(_fy) >= 0 and len(_fy) == 48)
_evh2, _sur2 = usage_forecast.ev_hourly_history(
    _sums_ev, ["sensor.ev"], None, [], usage_base_epoch - 48 * HOUR_S, usage_base_epoch)
check("ev history: the car's kWh per hour, no surplus without solar statistics",
      _sur2 is None and len(_evh2) == 48 and abs(sum(_evh2.values()) - 8.0) < 1e-6)
_sums_sol = {
    "sensor.imp": _ev_sums(50, lambda e: 1.0 + (4.0 if (e // HOUR_S) % 24 == 17 else 0.0)),
    "sensor.exp": _ev_sums(50, lambda e: 2.0),
    "sensor.pv": _ev_sums(50, lambda e: 3.0),
    "sensor.ev": _ev_sums(50, lambda e: 4.0 if (e // HOUR_S) % 24 == 17 else 0.0),
}
_evh3, _sur3 = usage_forecast.ev_hourly_history(
    _sums_sol, ["sensor.ev"], (["sensor.imp"], ["sensor.exp"], ["sensor.pv"], None, None), ["sensor.pv"],
    usage_base_epoch - 24 * HOUR_S, usage_base_epoch)
_e17 = [e for e in _evh3 if (e // HOUR_S) % 24 == 17][0]
check("ev history: solar surplus = solar minus the house without the car (3 - 2 = 1 kWh, also while charging)",
      abs(_sur3[_e17] - 1.0) < 1e-6 and all(abs(v - 1.0) < 1e-6 for v in _sur3.values()))

# ev_runtime: the card's edits, the running session, the forecast
ev_runtime = _load("ev_runtime")
_rt = ev_runtime.EvRuntime()
_rt.history = (_evh, _sur)
_conf1 = {"phases": 3, "min_current": 6, "max_current": 16, "predict": True, "cars": [_car]}
_n1 = datetime(2026, 10, 12, 14, 20, tzinfo=_tz)
_tot0, _a0 = _rt.update(_conf1, _n1, _tz, 6, [0.0] * 121, 0.0, 100.0)
check("ev runtime: predictions are proposals first, not in the forecast (as of 2026.12.24.11)",
      sum(_tot0) == 0 and _a0["total_kwh"] == 0 and all(s["proposed"] and not s["enabled"] for s in _a0["sessions"]))
_rt.save("h:2026-10-12T18", {"enabled": True}, int(_n1.timestamp()))
_tot1, _a1 = _rt.update(_conf1, _n1, _tz, 6, [0.0] * 121, 0.0, 100.0)
check("ev runtime: predicted sessions, one taken over, with the single car, in %, and the evening session in the forecast",
      [s["id"] for s in _a1["sessions"]][:2] == ["h:2026-10-12T18", "h:2026-10-14T11"]
      and _a1["sessions"][0]["car"] == "c1" and _a1["sessions"][0]["target_soc"] == 80
      and abs(sum(_tot1) - _a1["total_kwh"]) < 0.01 and _tot1[4] > 0)
check("ev runtime: a solar session without surplus warns, and is in the list with a red border",
      _a1["sessions"][1]["warning"] == "no_surplus" and _a1["sessions"][1]["solar_history"] is True)
_rt.save("h:2026-10-12T18", {"start_soc": 30, "current_a": 16}, int(_n1.timestamp()))
_tot2, _a2 = _rt.update(_conf1, _n1, _tz, 6, [0.0] * 121, 0.0, 100.0)
_s18 = _a2["sessions"][0]
check("ev runtime: an edit (start 30%) makes it 'edited', 30 kWh at 16 A, and keeps the average for 'back to average'",
      _s18["label"] == "edited" and _s18["kwh"] == 30.0 and _s18["current_a"] == 16 and _s18["power_kw"] == 11.04
      and _s18["history"]["start_soc"] == 64 and abs(sum(_tot2) - 30.0 - (_a2["total_kwh"] - 30.0)) < 0.01)
_mid = _rt.save(None, {"start": int(datetime(2026, 10, 13, 9, 30, tzinfo=_tz).timestamp()), "kwh": 5.0, "mode": "fixed"}, int(_n1.timestamp()))
_tot3, _a3 = _rt.update(_conf1, _n1, _tz, 6, [0.0] * 121, 0.0, 100.0)
check("ev runtime: a manual session lands in order, on the whole hour, labelled 'manual'",
      [s["id"] for s in _a3["sessions"]][1] == _mid and _a3["sessions"][1]["label"] == "manual"
      and _a3["sessions"][1]["start"].startswith("2026-10-13T09:00"))
# the charger starts at 17:50: the 18:00 session runs and starts now (17:00 hour)
_n4 = datetime(2026, 10, 12, 17, 50, tzinfo=_tz)
_tot4, _a4 = _rt.update(_conf1, _n4, _tz, 6, [0.0] * 121, 7400.0, 100.0)
_r4 = _a4["sessions"][0]
check("ev runtime: charging 10 min early -> that session runs, starting in the current hour",
      _r4["running"] and _r4["id"] == "h:2026-10-12T18" and _r4["start"].startswith("2026-10-12T17:00"))
_rt.save("h:2026-10-12T18", {"start": int(datetime(2026, 10, 13, 20, tzinfo=_tz).timestamp()), "target_soc": 75}, int(_n4.timestamp()))
_tot5, _a5 = _rt.update(_conf1, datetime(2026, 10, 12, 18, 30, tzinfo=_tz), _tz, 6, [0.0] * 121, 7400.0, 107.0)
_r5 = _a5["sessions"][0]
check("ev runtime: a running session keeps its start (the target can change: 30 -> 75% = 27 kWh); 7 kWh delivered counts, 20 stays planned",
      _r5["start"].startswith("2026-10-12T17:00") and _r5["delivered_kwh"] == 7.0 and _r5["kwh"] == 27.0
      and abs(sum(_tot5[1:]) + _tot5[0] * 0.5 - (20.0 + 5.0)) < 0.05)  # + the 5 kWh manual session
_rt.update(_conf1, datetime(2026, 10, 12, 19, 0, tzinfo=_tz), _tz, 6, [0.0] * 121, 0.0, 120.0)
_tot6, _a6 = _rt.update(_conf1, datetime(2026, 10, 12, 19, 11, tzinfo=_tz), _tz, 6, [0.0] * 121, 0.0, 120.0)
check("ev runtime: 10 minutes without power -> the session is done, on the card as completed with what went in (2026.10.37)",
      _rt.running is None and "h:2026-10-12T18" in _rt.done
      and [(s["completed"], s["charged_kwh"], s["running"]) for s in _a6["sessions"] if s["id"] == "h:2026-10-12T18"] == [(True, 20.0, False)])
_tot6b, _a6b = _rt.update(_conf1, datetime(2026, 10, 13, 1, 1, tzinfo=_tz), _tz, 6, [0.0] * 121, 0.0, 120.0)
check("ev runtime: ... until 6 hours after the charging stopped (19:00 -> gone at 01:00)",
      not any(s["id"] == "h:2026-10-12T18" for s in _a6b["sessions"]) and "h:2026-10-12T18" not in _rt.finished)
_rt2 = ev_runtime.EvRuntime()
_tot7, _a7 = _rt2.update({**_conf1, "predict": False}, _n1, _tz, 6, [0.0] * 121, 3000.0, 50.0)
check("ev runtime: prediction off -> empty list; a charge without a session becomes a manual running session",
      len(_a7["sessions"]) == 1 and _a7["sessions"][0]["label"] == "manual" and _a7["sessions"][0]["running"]
      and _a7["sessions"][0]["start"].startswith("2026-10-12T14:00"))
_rt2.remove(_a7["sessions"][0]["id"])
check("ev runtime: removing a manual session deletes it (and stops following it)", _rt2.manual == [] and _rt2.running is None)
_rt3 = ev_runtime.EvRuntime()
_rt3.restore(_rt.as_store())
check("ev runtime: the store round-trips", _rt3.as_store() == _rt.as_store())
# two solar sessions the same day share the surplus
_rt4 = ev_runtime.EvRuntime()
_h = lambda hh: int(datetime(2026, 10, 12, hh, tzinfo=_tz).timestamp())
_rt4.save(None, {"start": _h(11), "kwh": 6.0, "mode": "solar"}, _h(10))
_rt4.save(None, {"start": _h(11), "kwh": 6.0, "mode": "solar"}, _h(10))
_net4 = [0.0] * 121
_net4[1] = 6.0
_net4[2] = 6.0  # 11:00 and 12:00
_tot8, _a8 = _rt4.update({**_conf1, "cars": []}, datetime(2026, 10, 12, 10, 0, tzinfo=_tz), _tz, 6, _net4, 0.0, None)
check("ev runtime: two solar sessions share the surplus (6 + 6 kWh, not 12 + 6)",
      abs(sum(_tot8) - 12.0) < 0.01 and _tot8[1] == 6.0 and _tot8[2] == 6.0)

# ---------------------------------------------------------------------------
# 2026.10.13: the rest of a charge in blocks isn't dropped once the first block lifted the dip above the threshold
# ---------------------------------------------------------------------------
# 20:00, 12 kWh, threshold 9 + Safety buffer 1, -0.5 kWh an hour until 05:00; cheap (0.10) at 21:00 and 03:00 (30 min each)
_fu_price = [0.30] * 192
for _u in (84, 85, 108, 109):
    _fu_price[_u] = 0.10
_fu_net = [-0.5] * 9 + [2.0] * 20 + [-0.5] * 40
def _fu(now, batt, net, prev, unit, floor=None):
    fc = forecasting.build_battery_forecast(net, batt, now, 5.0, 5.0, 1.0, 1.0)
    rates = forecasting.grid_charge_rates(net, now, 3.0, 5.0, 192, 1.0, 1.0)
    return plans.compute_low_charge_plan(prev, unit, fc, now, 3.0, 9.0, 0.5, 30.0, [0.5] * 121, _fu_price, 48, batt,
                                         high_threshold_kwh=33.0, charge_efficiency=1.0, discharge_efficiency=1.0,
                                         charge_rates=rates, charge_buffer_kwh=1.0, min_charge_units=2, floor_kwh=floor)
_fu1 = _fu(datetime(2026, 10, 13, 20, 0), 12.0, _fu_net, None, 80)
check("follow-up: 2.5 kWh in two blocks - 1.5 at 21:00 and 1.0 at 03:00",
      [b["start_unit"] for b in _fu1["blocks"]] == [84, 108] and [b["kwh"] for b in _fu1["blocks"]] == [1.5, 1.0])
_fu2 = _fu(datetime(2026, 10, 13, 21, 0), 11.5, _fu_net[1:], _fu1, 84)
check("follow-up: while the first block runs the plan gets follow_up_until = the end of the last block (03:30)",
      _fu2["follow_up_until"] == int(datetime(2026, 10, 14, 3, 30).timestamp()) and _fu2["start_unit"] == 84)
# after the first block: 12.75 kWh, the dip's lowest point now 9.0 - not under the threshold any more
_fu3 = _fu(datetime(2026, 10, 13, 21, 30), 12.75, _fu_net[1:], _fu2, 86)
# (2026.10.34: the buffer part comes with the next charge where it fits under
# 100% - here the next day's sun fills the battery, so it isn't bought; up to
# then the second block stayed: 1.0 kWh at 03:00)
check("follow-up: a dip only into the buffer that doesn't fit later (the sun fills the battery the next day) isn't bought (2026.10.34)",
      not _fu3["active"] and _fu3["follow_up_until"] == _fu2["follow_up_until"])
_fu3b = _fu(datetime(2026, 10, 13, 21, 30), 12.25, _fu_net[1:], _fu2, 86)
check("follow-up: what keeps the dip at the threshold itself (8.5 -> 9) is still bought before it, at 03:00",
      _fu3b["active"] and _fu3b["start_unit"] == 108 and _fu3b.get("follow_up"))
check("follow-up: without it the second block was dropped (the old behaviour)",
      not _fu(datetime(2026, 10, 13, 21, 30), 12.75, _fu_net[1:], {**_fu2, "follow_up_until": None}, 86)["active"])
check("follow-up: the marker is carried while nothing is needed, and ends at its time",
      _fu(datetime(2026, 10, 13, 21, 30), 14.0, _fu_net[1:], _fu2, 86) == {"active": False, "breach_unit": 999999, "follow_up_until": _fu2["follow_up_until"]}
      and not _fu(datetime(2026, 10, 14, 3, 45), 9.6, _fu_net[8:], _fu2, 96 + 15)["active"])
# (a smaller solar day after it, so the band charge fits under 100 % at the peak)
_fu_net2 = [-0.5] * 9 + [0.5] * 20 + [0.0] * 40
_fu5 = _fu(datetime(2026, 10, 13, 21, 30), 12.75, _fu_net2[1:], _fu2, 86, floor=7.0)
check("follow-up: in solar deficit mode too (the band up to deficit minimum + buffer)",
      _fu5["active"] and _fu5["target_kwh"] == 1.0 and _fu5["follow_up_until"] == _fu2["follow_up_until"]
      and not _fu(datetime(2026, 10, 13, 21, 30), 12.75, _fu_net2[1:], {**_fu2, "follow_up_until": None}, 86, floor=7.0)["active"])

# ---------------------------------------------------------------------------
# 2026.10.14: a full charge session worked out with another capacity / max SOC is planned again;
# the charging phase keeps its blocks; a stored session from another day isn't revived
# ---------------------------------------------------------------------------
_fc_now = datetime(2026, 10, 13, 21, 0)
_fc_price = [0.30] * 84 + [0.10] * 4 + [0.30] * 8 + [0.12] * 80 + [0.30] * 16
_fc_rates = [0.3932] * 192
def _fcp(prev, high, unit=84, now=_fc_now, batt=6.06, soc=40.4):
    return plans.compute_full_charge_plan(prev, unit, now, 14, 17.2, soc, 120, 30.0, batt, high, [0.2] * 121, 7.0,
                                          _fc_price, [batt] * 72, 52.5, 55.2, charge_efficiency=1.0,
                                          charge_rates=_fc_rates, min_charge_units=2)
_fc30 = _fcp(None, 33.0)
# 2026.11.14: one session with the 2-hour balancing wait after it - not the cheap hour now plus the
# night: the 27 kWh in one go in the 0.12 night, the hold right after it (as of 2026.11.15 the session
# half an hour longer for the slower last part)
check("full charge: worked out with 33 kWh max (capacity 30): 27 kWh as one session, the hold after it",
      _fc30["phase"] == "scheduled" and _fc30["start_unit"] == 96 and _fc30["high_threshold_kwh"] == 33.0
      and _fc30["end_unit"] == 168 and len(_fc30["blocks"]) == 1
      and _fc30["hold_start_unit"] == 168 and _fc30["hold_end_unit"] == 176
      and _fc30["end_at"] == int(datetime(2026, 10, 14, 18, 0).timestamp()))
_fc15 = _fcp(_fc30, 16.5)
check("full charge: the capacity is now 15 (max 16.5): planned again, not started with 27 kWh",
      _fc15["phase"] == "scheduled" and _fc15["deficit_kwh"] == round(16.5 - 6.06, 3) and _fc15["high_threshold_kwh"] == 16.5)
# (as of 2026.11.14 the session starts at midnight, after the 0.10 hour - checked when it starts)
_fc_mid = datetime(2026, 10, 14, 0, 0)
_fcc = _fcp(_fc15, 16.5, unit=96, now=_fc_mid)
_fcc_card = display.card_plans(_fcc, {"active": False}, {"active": False}, {"active": False}, {"active": False}, 96,
                               _fc_mid, 6.06, 15.0)["buy"]
check("full charge: the charging phase keeps the blocks - the card shows this session (all its blocks, to the level it ends at - 2026.10.33), not the whole charge",
      _fcc["phase"] == "charging" and _fcc["block_kwh"] == _fc15["block_kwh"] and _fcc["blocks"] == _fc15["blocks"]
      and _fcc_card["energy_kwh"] == round(_fc15["planned_kwh"], 2)
      and _fcc_card["target_level_kwh"] == round(min(_fc15["blocks"][-1]["target_level_kwh"], 15.0), 2)
      and display.charge_display(_fcc, {"active": False}, {"active": False}, {"active": False}, 96, _fc_mid)[0]
      == round(_fc15["block_kwh"], 2))
check("full charge: a stored session of another day (its end time passed) isn't picked up again at the same time of day",
      _fcp({**_fcc, "end_at": int(datetime(2026, 10, 12, 22, 0).timestamp())}, 16.5)["phase"] == "scheduled")
check("full charge: a stored charging session without the new fields (older version) still runs on",
      _fcp({k: v for k, v in _fcc.items() if k not in ("high_threshold_kwh", "end_at")}, 16.5, unit=96, now=_fc_mid)["phase"] == "charging")

# 2026.11.14: the full charge planned with its balancing wait - a 1-hour charge needs a 3-hour stretch:
# the cheapest single hour (0.10) followed by 0.40 hours loses to a flat 0.15 stretch, the house's usage
# over the hold counted at the buy price
_fs_price = [0.30] * 8 + [0.10] * 4 + [0.40] * 8 + [0.30] * 4 + [0.15] * 12 + [0.30] * 12
_fs = plans._full_session_window(_fs_price, [1.75] * 48, [1.0] * 12, 0, 0, 48, 7.0, 1.0, 8)
check("full charge + balancing: a 1-hour charge gets a 3-hour stretch - the flat 0.15 one, not the cheap hour before 0.40",
      _fs == (24, 4) and plans._full_session_window(_fs_price, [1.75] * 48, [0.0] * 12, 0, 0, 48, 7.0, 1.0, 8) == (8, 4)
      and plans._full_session_window(_fs_price, [1.75] * 48, [1.0] * 12, 0, 0, 6, 7.0, 1.0, 8) == (0, 4)
      and plans._full_session_window(_fs_price, [1.75] * 48, [1.0] * 12, 0, 0, 3, 7.0, 1.0, 8) is None)
_fs_plan = plans.compute_full_charge_plan(None, 0, datetime(2026, 11, 7, 0, 0), 14, 20.0, 70.0, 120, 30.0, 21.0, 31.5,
                                          [1.0] * 48, 7.0, _fs_price, [21.0] * 12, 52.0, 55.8, charge_efficiency=1.0,
                                          charge_rates=[1.75] * 48, min_charge_units=2)
_fs_card = display.card_plans(_fs_plan, {"active": False}, {"active": False}, {"active": False}, {"active": False}, 0,
                              datetime(2026, 11, 7, 0, 0), 21.0, 30.0)["buy"]
_fs_fc = plans.compose_forecast_adjusted([21.0] * 12, {"active": False}, {"active": False}, 0, datetime(2026, 11, 7, 0, 0),
                                         full=_fs_plan, upper_limit_kwh=30.0)
_fs_h0, _fs_h1 = _fs_plan["hold_start_unit"] // 4, (_fs_plan["hold_end_unit"] - 1) // 4
check("full charge + balancing: the plan carries its hold (after the session, 2 hours), the card and the forecast show it",
      _fs_plan["phase"] == "scheduled" and _fs_plan["hold_start_unit"] == _fs_plan["end_unit"]
      and _fs_plan["hold_end_unit"] == _fs_plan["end_unit"] + 8 and len(_fs_plan["blocks"]) == 1
      and _fs_card["hold_until"][11:16] == "%02d:%02d" % divmod(_fs_plan["hold_end_unit"] * 15, 60)
      and all(_fs_fc[h] >= 30.0 for h in range(_fs_h0, _fs_h1 + 1)))
# 2026.11.15: over the planned hold the unclipped forecast can be above the top (the session's kWh on a
# battery that was fuller than planned) - pinning it down to the top made the clipped line dip by the
# overshoot and come back (installation A, 7 Nov 04:00-06:00)
_fs_over = plans.compose_forecast_adjusted([38.4] * 12, {"active": False}, {"active": False}, 0, datetime(2026, 11, 7, 0, 0),
                                           full=_fs_plan, upper_limit_kwh=30.0)
_fs_clip, _ = forecasting.clip_at_capacity(_fs_over, 30.0, 30.0)
check("full charge + balancing: over the hold the line stays at the top - no dip when the forecast is above it",
      min(_fs_clip) >= 29.99 and all(v >= 30.0 for v in _fs_over))
_fs_hold = plans.compute_full_charge_plan({**_fs_plan, "phase": "scheduled"}, _fs_plan["start_unit"], datetime(2026, 11, 7, 0, 0) + timedelta(minutes=15 * _fs_plan["start_unit"]),
                                          14, 20.0, 70.0, 120, 30.0, 21.0, 31.5, [1.0] * 48, 7.0, _fs_price, [21.0] * 12, 52.0, 55.8,
                                          charge_efficiency=1.0, charge_rates=[1.75] * 48, min_charge_units=2)
check("full charge + balancing: the charging phase keeps the planned hold",
      _fs_hold["phase"] == "charging" and _fs_hold["hold_end_unit"] == _fs_plan["hold_end_unit"])

# 2026.11.15 (installation A, 7 Nov): the session was planned to 04:00, the battery was full at 04:27 -
# the window had run out, and the "don't hold again right away" flag of the timed-out hold the day
# before kept it from balancing; it charged again at 06:54 and planned another full charge
_gr_now = datetime(2026, 11, 7, 1, 15)
_gr_sched = {**_fs_plan, "start_unit": 5, "end_unit": 16, "hold_start_unit": 16, "hold_end_unit": 24,
             "retry_after_timeout": True, "end_at": int(datetime(2026, 11, 7, 4, 0).timestamp())}
def _grp(prev, unit, soc, volt=53.5):
    now = datetime(2026, 11, 7, 0, 0) + timedelta(minutes=15 * unit)
    return plans.compute_full_charge_plan(prev, unit, now, 14, 20.0, soc, 120, 30.0, 30.0 * soc / 100, 31.5,
                                          [1.0] * 48, 7.0, _fs_price, [21.0] * 12, volt, 55.8, charge_efficiency=1.0,
                                          charge_rates=[1.75] * 48, min_charge_units=2)
_gr_c = _grp(_gr_sched, 5, 73.0)
_gr_late = _grp(_gr_c, 17, 98.0)
_gr_full = _grp(_gr_late, 18, 99.6)
_gr_low = _grp(_gr_c, 17, 80.0)
_gr_over = _grp(_gr_c, 21, 98.0)
check("full charge: a session starting clears the 'no hold right away' flag of a timed-out hold",
      _gr_c["phase"] == "charging" and _gr_c["retry_after_timeout"] is False)
check("full charge: the window ran out at 98 % - it charges on to full, then the balancing wait",
      _gr_late["phase"] == "charging" and _gr_late.get("grace") and _gr_full["phase"] == "holding"
      and _gr_low["phase"] != "charging" and _gr_over["phase"] != "charging")
check("full charge: full after its window, outside the grace too - the fresh evaluation now holds (no flag)",
      _grp({k: v for k, v in _gr_c.items()}, 22, 99.7)["phase"] == "holding")
check("full charge: the session planned half an hour longer for the slower last part",
      _fs_plan["end_unit"] - _fs_plan["start_unit"] == plans._full_session_window(
          _fs_price, [1.75] * 48, [1.0] * 12, 0, 0, 48, _fs_plan["target_kwh"], 1.0, 8)[1] + plans.FULL_TAPER_UNITS)

# 2026.11.16: with a shortfall to plan for, every quarter at or below the price limit is taken from the
# grid (also sunny ones, at 0 kWh) as long as the battery stays under the top - unplanned loads and peaks
# then come from the grid at the low price; no shortfall, no grid use
_sg_rates = [1.4] * 24
_sg_buy = [0.20] * 12 + [0.30] * 12
_sg_hold = [0.25] * 4 + [0.0] * 4 + [0.25] * 16           # 01:00-02:00 the sun covers the house
def _sgs(reqs, base, cap=30.0):
    out: list = []
    ch = plans._schedule_charge(reqs, _sg_rates, _sg_buy, _sg_buy, 0, 24, 1.75, 0.9, 2, base, 0, cap,
                                hold_rates=_sg_hold, hold_factor=0.95, holds_out=out)
    return ch, out
_sg_ch, _sg_h = _sgs([(24, 1.0, True)], [20.0, 19.0, 18.0, 17.0, 16.0, 15.0])
check("grid use: with a shortfall every cheap quarter (0.20 <= 0.20 / 0.855) from the grid, sunny ones too, the dear ones not",
      set(_sg_h) | set(_sg_ch) >= set(range(12)) and {4, 5, 6, 7} <= set(_sg_h) and not set(_sg_h) & set(range(12, 24)))
_sg_ch2, _sg_h2 = _sgs([], [20.0, 19.0, 18.0, 17.0, 16.0, 15.0])
_sg_ch3, _sg_h3 = _sgs([(24, 1.0, True)], [27.0, 28.5, 29.9, 29.0, 28.0, 27.0])
check("grid use: no shortfall - nothing from the grid; the battery near the top - only what still fits under it",
      _sg_h2 == [] and _sg_ch2 == [] and len(_sg_h3) < len(_sg_h))

# 2026.11.19: every plan in time order for the status card's planning panel
_po_now = datetime(2026, 11, 7, 22, 0)
_po_low = {"active": True, "start_unit": 98, "end_unit": 101, "blocks": [
    {"start_unit": 98, "end_unit": 101, "kwh": 5.1, "target_level_kwh": 20.0},
    {"start_unit": 112, "end_unit": 114, "kwh": 3.4, "target_level_kwh": 23.0}],
    "grid_units": [89, 90, 101, 102, 103, 104], "grid_unit_kwh": [0.1, 0.1, 0.0, 0.0, 0.2, 0.2]}
_po_spike = {"active": True, "charge_start_unit": 120, "charge_end_unit": 122, "charge_needed_kwh": 2.0,
             "charge_target_level_kwh": 28.0, "discharge_start_unit": 140, "discharge_end_unit": 142,
             "discharge_target_kwh": 4.0}
_po_neg = {"active": True, "discharge_start_unit": 150, "discharge_end_unit": 152, "discharge_needed_kwh": 3.0,
           "target_after_discharge_kwh": 10.0, "charge_start_unit": 154, "charge_end_unit": 158,
           "achievable_charge_kwh": 8.0, "level_at_start_kwh": 10.0, "solar_export_start_unit": 152,
           "solar_export_end_unit": 154}
_po_full = {"active": True, "phase": "scheduled", "start_unit": 130, "end_unit": 132, "hold_end_unit": 140,
            "blocks": [{"start_unit": 130, "end_unit": 132, "kwh": 3.0, "target_level_kwh": 31.0}]}
_po = display.plan_overview(_po_full, _po_neg, _po_spike, _po_low, {"active": False}, 88, _po_now, 30.0,
                            [0.20 + 0.001 * u for u in range(192)], [0.10] * 192)
_po_kinds = [i["kind"] for i in _po]
check("planning panel: every plan in time order - grid, charges, spike, full charge (with its hold), negative price",
      _po_kinds == ["grid", "charge", "grid", "charge", "spike_charge", "full_charge", "spike_sell", "negative_sell",
                    "solar_export", "negative_charge"]
      and _po[0]["start"].startswith("2026-11-07T22:15") and abs(_po[0]["kwh"] - 0.2) < 1e-9
      and _po[1]["soc"] == 67 and _po[2]["kwh"] == 0.4 and _po[5]["hold_until"].startswith("2026-11-08T11:00")
      and _po[5]["soc"] == 100 and _po[6]["price"] == 0.10 and _po[1]["price"] == round(0.20 + 0.001 * 99, 4))

# ---------------------------------------------------------------------------
# 2026.10.16: heat pump model (heatpump.py, heatpump_runtime.py)
# ---------------------------------------------------------------------------
heatpump = _load("heatpump")
heatpump_runtime = _load("heatpump_runtime")
import math as _m
import random as _rnd
from datetime import date as _date
_rnd.seed(1)
_hp_today = _date(2026, 10, 13)
def _hp_journal(days=400, base=3.1, tb=15.5, b=0.92, wind=0.03, sun=-0.35, noise=0.5, start_offset=0):
    rows, prev = [], None
    for i in range(days + start_offset, start_offset, -1):
        d = _hp_today - timedelta(days=i)
        doy = d.timetuple().tm_yday
        t = 10 - 8 * _m.cos((doy - 15) / 365 * 2 * _m.pi) + _rnd.gauss(0, 3)
        w = abs(_rnd.gauss(4, 2))
        so = max(0.0, _rnd.gauss(8 + 6 * _m.sin((doy - 80) / 365 * 2 * _m.pi), 3))
        teff = 0.7 * t + 0.3 * (prev if prev is not None else t)
        prev = t
        hdd = max(0.0, tb - teff)
        e = base + b * hdd + wind * w * hdd + sun * so * (1 if hdd > 0 else 0) + _rnd.gauss(0, noise)
        hours = [0.03] * 24
        for hh in (6, 7, 12):
            hours[hh] = 0.1
        rows.append({"d": d.isoformat(), "e": round(max(e, 0.2), 3), "t": round(t, 2), "w": round(w, 2), "s": round(so, 2), "hours": hours})
    return rows
_hpj = _hp_journal()
_hpm = heatpump.fit(_hpj, _hp_today)
_hps = heatpump.summary(_hpm)
check("heat pump: the energy signature is found back (balance 15.5 C, 0.92 kWh/degree, base 3.1, sun -0.35, wind 0.03)",
      abs(_hps["balance_temp_c"] - 15.5) <= 0.5 and abs(_hps["kwh_per_degree_day"] - 0.92) < 0.08
      and abs(_hps["base_kwh_day"] - 3.1) < 0.4 and abs(_hps["solar_kwh_per_kwh"] + 0.35) < 0.1
      and abs(_hps["wind_kwh_per_ms_degree"] - 0.03) < 0.012 and _hps["r2"] > 0.9)
check("heat pump: too few days -> no model", heatpump.fit(_hpj[-10:], _hp_today) is None)
# frost days from long ago keep weight until newer days of their class come
_teffs = heatpump.effective_temps(_hpj)
_w = heatpump._weights(_hpj, _teffs, _hp_today)
_oldest_cold = min((r for r in _hpj), key=lambda r: _teffs[r["d"]])
_idx = _hpj.index(_oldest_cold)
check("heat pump: the coldest days keep weight (newest of their temperature class), ordinary old days fade",
      _w[_idx] >= 0.5 and min(_w) < 0.1)
# the fast part
_bump = [dict(r) for r in _hpj]
for r in _bump[-4:]:
    r["e"] = round(heatpump.predict_row(_hpm, r, heatpump.effective_temps(_bump)[r["d"]]) * 1.2, 3)
check("heat pump: 4 days 20 % above the model -> correction 1.2", abs(heatpump.correction(_hpm, _bump, _hp_today) - 1.2) < 0.02)
check("heat pump: no difference -> no correction", heatpump.correction(_hpm, _hpj, _hp_today) in (1.0,) or abs(heatpump.correction(_hpm, _hpj, _hp_today) - 1) < 0.15)
# weather forecast per day
from zoneinfo import ZoneInfo as _ZI2
_tzA = _ZI2("Europe/Amsterdam")
_hourly = [{"datetime": datetime(2026, 10, 14, h, tzinfo=_tzA).isoformat(), "temperature": 8.0 + (h % 4), "wind_speed": 18.0, "wind_bearing": 270} for h in range(24)]
_daily = [{"datetime": datetime(2026, 10, 14 + k, 12, tzinfo=_tzA).isoformat(), "temperature": 12.0, "templow": 4.0, "wind_speed": 36.0, "wind_bearing": 90} for k in range(5)]
_wd = heatpump.weather_days(_hourly, _daily, _tzA, 1 / 3.6)
check("heat pump: weather per day - hourly mean where the day is complete, else (max + min) / 2; km/h -> m/s",
      _wd["2026-10-14"]["t"] == 9.5 and _wd["2026-10-14"]["w"] == 5.0 and _wd["2026-10-14"]["wd"] == 270.0
      and _wd["2026-10-15"]["t"] == 8.0 and _wd["2026-10-15"]["w"] == 10.0)
check("heat pump: wind direction is averaged as a vector (350 and 10 -> 0)", heatpump.mean_direction([350, 10]) in (0.0, 360.0))
# forecast days and spreading over the hours
_fd = heatpump.forecast_days(_hpm, _hpj, {"2026-10-13": {"t": 5.0, "w": 4.0}, "2026-10-14": {"t": 5.0, "w": 4.0}}, [_hp_today, _hp_today + timedelta(days=1), _hp_today + timedelta(days=2)])
check("heat pump: a cold day is forecast by the model, a day without weather gets none",
      _fd[1]["kwh"] > 10 and _fd[2]["kwh"] is None)
_shape = heatpump.hourly_shape(_hpj, _hp_today)
check("heat pump: the hourly pattern comes from the recent days (7:00 more than 3:00), shares add up to 1",
      _shape[7] > _shape[3] * 2 and abs(sum(_shape) - 1) < 1e-9)
_h0 = int(datetime(2026, 10, 13, 20, tzinfo=_tzA).timestamp())
_sp = heatpump.spread({"2026-10-13": 24.0, "2026-10-14": 12.0}, [1 / 24] * 24, _h0, 30, _tzA)
check("heat pump: day totals spread over the forecast hours", _sp[0] == 1.0 and _sp[4] == 0.5 and len(_sp) == 30)
# rows from hourly statistics
_e_hourly = {int(datetime(2026, 10, 12, h, tzinfo=_tzA).timestamp()): 0.5 for h in range(24)}
_t_hourly = {int(datetime(2026, 10, 12, h, tzinfo=_tzA).timestamp()): 10.0 for h in range(24)}
_rows = heatpump.build_rows(_date(2026, 10, 12), _date(2026, 10, 12), _tzA, _e_hourly, _t_hourly)
check("heat pump: a journal row from hourly statistics (12 kWh, 10 C, the hours kept)",
      _rows[0]["e"] == 12.0 and _rows[0]["t"] == 10.0 and len(_rows[0]["hours"]) == 24)
check("heat pump: states - active in the cold, summer when warm, learning without enough heating days",
      heatpump.state_of(_hpm, _fd[:2], 100) == "active"
      and heatpump.state_of(_hpm, [{"kwh": 3.0, "teff": 19.0}], 100) == "summer"
      and heatpump.state_of(_hpm, _fd[:2], 5) == "learning" and heatpump.state_of(None, [], 0) == "learning")
# cooling branch
_cool = _hp_journal(days=300)
for r in _cool:
    if r["t"] > 18:
        r["e"] = round(r["e"] + 0.5 * (r["t"] - 18), 3)
_hpc = heatpump.fit(_cool, _hp_today, with_cooling=True)
# (as of 2026.10.17 the cooling temperature can be found from 16 degC)
check("heat pump: with cooling data a cooling branch is found above its own temperature (also below 20 degC)",
      _hpc["tc"] is not None and 17.0 <= _hpc["tc"] <= 19.0 and heatpump.summary(_hpc)["cooling_kwh_per_degree_day"] > 0.3)
# runtime
_rt_hp = heatpump_runtime.HeatPumpRuntime()
_rt_hp.merge(_hpj, _hp_today)
_now_hp = datetime(2026, 10, 13, 20, 10, tzinfo=_tzA)
_rt_hp.sample(_now_hp, _tzA, t_out=7.0, wind=5.0, wind_dir=250, setpoint=20.5, sun_today=3.0)
_weather = {(_hp_today + timedelta(days=k)).isoformat(): {"t": 6.0 + k, "w": 4.0, "wd": 240.0} for k in range(5)}
_tot_hp, _att_hp, _used_hp = _rt_hp.compute("separate", _now_hp, _tzA, _h0, 121, _weather, {}, 6)
check("heat pump runtime: active, 5 days on the card, the forecast filled for 121 hours (past the weather: the average)",
      _used_hp and _att_hp["state"] == "active" and len(_att_hp["days"]) == 5 and all(v > 0 for v in _tot_hp)
      and _att_hp["model"]["balance_temp_c"] == _hps["balance_temp_c"] and _att_hp["classes"] and _att_hp["points"])
_tot_none, _att_none, _ = _rt_hp.compute("none", _now_hp, _tzA, _h0, 121, _weather, {}, 6)
check("heat pump runtime: no own metering -> only the weather difference is added (can be negative), nothing past the weather",
      any(v != 0 for v in _tot_none[:48]) and all(v == 0 for v in _tot_none[-20:]))
_rt_hp.sample(datetime(2026, 10, 14, 0, 5, tzinfo=_tzA), _tzA, t_out=5.0, wind=3.0)
_row13 = next(r for r in _rt_hp.journal if r["d"] == "2026-10-13")
# (as of 2026.11.55) one live hour of wind isn't the day's: no w / wd in the row (12 hours needed - see below)
check("heat pump runtime: at midnight the live day goes into the journal (setpoint, sun forecast; wind only with 12 hours)",
      _row13.get("wd") is None and _row13.get("w") is None and _row13.get("sp") == 20.5 and _rt_hp.live["d"] == "2026-10-14")
_rt2_hp = heatpump_runtime.HeatPumpRuntime()
_rt2_hp.merge(_hpj[-12:], _hp_today)
_t2, _a2, _u2 = _rt2_hp.compute("separate", _now_hp, _tzA, _h0, 121, _weather, {}, 6)
check("heat pump runtime: too little history -> learning, not used, nothing added",
      not _u2 and _a2["state"] == "learning" and sum(_t2) == 0)
# 2026.10.16 (also): the house's cooling rate and its own heat
def _house_series(days=60, k=0.025, kw=0.002, ks=0.15, a=0.02, seed=7, glow=0.0):
    import random as _r
    rnd = _r.Random(seed)
    h0 = int(datetime(2026, 8, 14, 0, 0, tzinfo=_tzA).timestamp())
    indoor, outdoor, heat, wind, sun = {}, {}, {}, {}, {}
    tin, on, since = 21.0, False, 99
    for i in range(days * 24):
        h = h0 + i * 3600
        hod = datetime.fromtimestamp(h, _tzA).hour
        tout = 9 + 5 * _m.sin(i / 24 * 0.7) + 3 * _m.sin((hod - 9) / 24 * 2 * _m.pi)
        w = rnd.uniform(0, 8)
        s = max(0.0, 3.0 * _m.sin((hod - 6) / 14 * _m.pi)) if 6 <= hod <= 20 else 0.0
        if tin < 19.5:
            on = True
        elif tin > 21.0:
            on = False
        indoor[h], outdoor[h], wind[h], sun[h] = round(tin, 3), round(tout, 2), round(w, 2), round(s, 3)
        heat[h] = 1.5 if on else 0.0
        d = tin - tout
        since = 0 if on else since + 1
        # a floor still giving heat after the heat pump stopped
        floor = glow * _m.exp(-since / 3.0) if not on else 0.0
        tin += a - k * d - kw * w * d + ks * s + (0.6 if on else 0.0) + floor + rnd.gauss(0, 0.01)
    return indoor, outdoor, heat, wind, sun


_hin, _hout, _hheat, _hwind, _hsun = _house_series()
_th = heatpump.fit_thermal(_hin, _hout, _hheat, _hwind, _hsun)
check("house: the cooling rate is learned from the hours the heat pump didn't heat (k, wind, sun)",
      _th is not None and abs(_th["k"] - 0.025) < 0.004 and abs(_th["kw"] - 0.002) < 0.0008
      and abs(_th["ks"] - 0.15) < 0.04 and _th["n"] >= 48)
_pin, _pout, _pheat, _, _ = _house_series(ks=0.0)
_th_plain = heatpump.fit_thermal(_pin, _pout, _pheat)
# without the wind series its mean is folded in: 0.025 + 0.002 x 4 m/s
check("house: without wind statistics the cooling rate is still found (the mean wind folded in)",
      _th_plain is not None and abs(_th_plain["k"] - 0.033) < 0.006 and _th_plain["kw"] is None)
check("house: always heating -> nothing to learn",
      heatpump.fit_thermal(_hin, _hout, {h: 1.0 for h in _hheat}) is None)
_th_fixed = {"a": 0.0, "k": 0.025, "kw": None, "ks": None, "n": 200}
_pd = heatpump.stored_kwh_per_degree(_th_fixed, _hpm)
check("house: heat held per degC = (b / 24) / k", abs(_pd - round(_hpm["coef"][1] / 24 / 0.025, 2)) < 0.01)
_calm = [(8.0, 0.0, 0.0)] * 120
_eff = heatpump.house_effect(_th_fixed, _hpm, 24.0, 21.0, _calm)
# 24 -> 21 at 8 degC outdoor: t(n) = 8 + 16 x 0.975^n -> about 8 hours
check("house: 3 degC warmer than wanted -> coasts until it's back (simulated), the heat it holds",
      _eff["kind"] == "surplus" and 7 <= _eff["hours"] <= 9 and abs(_eff["kwh"] - 3 * _pd) < 0.05)
_eff_cold = heatpump.house_effect(_th_fixed, _hpm, 24.0, 21.0, [(0.0, 0.0, 0.0)] * 120)
check("house: colder outside -> back sooner", _eff_cold["hours"] < _eff["hours"])
_eff_def = heatpump.house_effect(_th_fixed, _hpm, 19.0, 21.0, _calm)
check("house: 2 degC colder -> that heat extra over the first hours",
      _eff_def["kind"] == "deficit" and _eff_def["hours"] == heatpump.DEFICIT_HOURS and abs(_eff_def["kwh"] - 2 * _pd) < 0.05)
check("house: within 0.3 degC of wanted -> no effect", heatpump.house_effect(_th_fixed, _hpm, 21.2, 21.0, _calm) is None)
_ah, _ach = heatpump.apply_house([1.0] * 24, {"kind": "surplus", "hours": 10, "kwh": 3.0}, 0.13)
check("house: coasting hours keep only the base, at most the heat the house holds",
      _ach == -3.0 and _ah[0] == 0.13 and _ah[2] == 0.13 and 0.13 < _ah[3] < 1.0 and _ah[4] == 1.0 and _ah[12] == 1.0)
_ah2, _ach2 = heatpump.apply_house([1.0] * 24, {"kind": "deficit", "hours": 6, "kwh": 3.0}, 0.13)
check("house: a deficit is spread over its hours", _ach2 == 3.0 and _ah2[0] == 1.5 and _ah2[6] == 1.0)
_hw = heatpump.hourly_weather(
    [{"datetime": datetime.fromtimestamp(_h0, _tzA).isoformat(), "temperature": 4.0, "wind_speed": 36.0}],
    {datetime.fromtimestamp(_h0 + 3600, _tzA).date().isoformat(): {"t": 7.0, "w": 2.0}}, _h0, 3, _tzA, 1 / 3.6, [0.0, 1.0])
check("house: hourly weather from the hourly forecast, else the day's mean; the solar forecast per hour",
      _hw[0] == (4.0, 10.0, 0.0) and _hw[1][0] == 7.0 and _hw[1][2] == 1.0 and _hw[2][2] is None)
_rt_hp.thermal = _th_fixed
_tot_house, _att_house, _ = _rt_hp.compute("separate", _now_hp, _tzA, _h0, 121, _weather, {}, 6, setpoint=21.0,
                                           indoor=24.0, hourly_weather=_calm)
_tot_plain, _att_plain, _ = _rt_hp.compute("separate", _now_hp, _tzA, _h0, 121, _weather, {}, 6, setpoint=21.0)
check("house runtime: a warmer house takes its heat off the forecast and the card's days, the attribute says until when",
      _att_house["house"]["kind"] == "surplus" and _att_house["house"]["kwh"] < 0
      and abs(sum(_tot_house) - sum(_tot_plain) - _att_house["house"]["kwh"]) < 0.05
      and abs(sum(d["kwh"] for d in _att_house["days"]) - sum(d["kwh"] for d in _att_plain["days"]) - _att_house["house"]["kwh"]) < 0.05
      and _att_house["house"]["until"] and _att_house["thermal"]["time_constant_h"] == 40.0
      and _att_house["thermal"]["kwh_per_degree"] == _pd)
_rt_hp.thermal = None
# a schedule (evening boost, night without) and a floor that keeps giving heat
check("house: without a floor giving heat long the usual 3 hours count as heating", _th["off_hours"] == 3)
_gin, _gout, _gheat, _gwind, _gsun = _house_series(glow=0.6)
_th_glow = heatpump.fit_thermal(_gin, _gout, _gheat, _gwind, _gsun)
check("house: a floor that measurably keeps giving heat -> 6 hours count as heating, the cooling rate stays right",
      _th_glow["off_hours"] == 6 and abs(_th_glow["k"] - 0.025) < 0.004)
_sp_j = [{"d": (_hp_today - timedelta(days=k)).isoformat(), "sp": 20.8} for k in range(1, 9)]
check("heat pump: the coming days are forecast with the last week's average wanted temperature, not this hour's",
      heatpump.typical_setpoint(_sp_j, _hp_today, 21.4, 21.5) == 20.8
      and heatpump.typical_setpoint([], _hp_today, 21.1, 21.5) == 21.1 and heatpump.typical_setpoint([], _hp_today, None, 21.5) == 21.5)
_sched = [20.5] * 24
for _hh in range(18, 23):
    _sched[_hh] = 21.6
_sched[18], _sched[19] = 20.8, 21.1  # the house follows the boost with a lag
for _hh in (23, 0, 1, 2, 3, 4, 5):
    _sched[_hh] = 21.2
_idays = {}
for _k in range(1, 21):
    _dd = (_hp_today - timedelta(days=_k)).isoformat()
    _idays[_dd] = [v + (0.05 if _k % 2 else -0.05) for v in _sched]
for _k in range(21, 40):  # summer weeks: warm house, no heating days
    _idays[(_hp_today - timedelta(days=_k)).isoformat()] = [24.0] * 24
_heat_days = {(_hp_today - timedelta(days=_k)).isoformat() for _k in range(1, 21)}
_prof = heatpump.indoor_profile(_idays, _heat_days)
check("house: the usual indoor temperature per hour from the newest heating days (the schedule in it)",
      _prof is not None and abs(_prof[20] - 21.6) < 0.06 and abs(_prof[2] - 21.2) < 0.06 and abs(_prof[12] - 20.5) < 0.06)
_summer_days = {(_hp_today - timedelta(days=_k)).isoformat() for _k in range(21, 40)}
check("house: warm summer days aren't 'usual' - without heating days no profile",
      heatpump.indoor_profile(_idays, set()) is None and heatpump.indoor_profile(_idays, _summer_days | {"x"}) is not None)
_usual20 = [_prof[(20 + i) % 24] for i in range(120)]
_usual19 = [_prof[(19 + i) % 24] for i in range(120)]
check("house: the evening boost itself is usual -> no 'colder than wanted' extra (against the wanted temperature it would be)",
      heatpump.house_effect(_th_fixed, _hpm, 21.1, 21.6, _calm, _usual19) is None
      and heatpump.house_effect(_th_fixed, _hpm, 21.1, 21.6, _calm)["kind"] == "deficit")
check("house: the night after the boost is usual too -> no 'warmer than wanted' (against the wanted temperature it would be)",
      heatpump.house_effect(_th_fixed, _hpm, 21.2, 20.5, _calm, [_prof[(1 + i) % 24] for i in range(120)]) is None
      and heatpump.house_effect(_th_fixed, _hpm, 21.2, 20.5, _calm)["kind"] == "surplus")
_eff_autumn = heatpump.house_effect(_th_fixed, _hpm, 23.4, 20.5, _calm, _usual20)
check("house: out of the summer, 23.4 degC against a usual 21.6 at this hour -> warmer than usual, back on its track later",
      _eff_autumn["kind"] == "surplus" and _eff_autumn["reference"] == "usual" and _eff_autumn["surplus_c"] == 1.8
      and _eff_autumn["hours"] > 0 and abs(_eff_autumn["kwh"] - 1.8 * _pd) < 0.05)
_rt4 = heatpump_runtime.HeatPumpRuntime()
_rt4.merge(_hpj, _hp_today)
_rt4.thermal = _th_fixed
_rt4.indoor_days = {d: v for d, v in _idays.items()}
_t4, _a4, _ = _rt4.compute("separate", _now_hp, _tzA, _h0, 121, _weather, {}, 6, setpoint=21.6, indoor=23.4, hourly_weather=_calm)
check("house runtime: the usual temperature per hour is the reference once there are heating days with indoor data",
      _a4["house"]["reference"] == "usual" and _a4["house"]["usual_c"] == 21.6 and _a4["house"]["difference_c"] == 1.8
      and _a4["house"]["kind"] == "surplus" and len(_a4["house"]["usual_profile"]) == 24)
# 2026.10.17: days left out of the fit, cooling from 16 degC, thermal from cool hours only
_coast = [dict(r) for r in _hpj]
for r in _coast[-12:]:
    r.update({"t": 10.0, "e": 0.3, "tid": -0.4})
_m_coast = heatpump.fit(_coast, _hp_today)
_no_tid = [{k: v for k, v in r.items() if k != "tid"} for r in _coast]
_m_no = heatpump.fit(_no_tid, _hp_today)
check("heat pump: cool days on which the house cooled down without heating are left out (coasting), the signature stays",
      sum(1 for v in _m_coast["left_out"].values() if v == "coasting") == 12
      and abs(_m_coast["coef"][1] - _hpm["coef"][1]) < 0.03 and abs(_m_no["coef"][1] - _hpm["coef"][1]) > 0.1
      and heatpump.summary(_m_coast)["coasting_days"] == 12)
_steady = [dict(r) for r in _coast]
for r in _steady[-12:]:
    r["tid"] = -0.1
check("heat pump: a house that stayed at its temperature isn't coasting",
      not any(v == "coasting" for v in heatpump.fit(_steady, _hp_today)["left_out"].values()))
_busy = [dict(r) for r in _coast]
for r in _busy[-12:]:
    r["hours"] = [0.5] * 24
check("heat pump: a cooling house while the heat pump heated all day (a cold snap) isn't coasting",
      not any(v == "coasting" for v in heatpump.fit(_busy, _hp_today)["left_out"].values()))
_jump = [dict(r) for r in _hpj]
_jump[-30]["e"] = 40.0
_m_jump = heatpump.fit(_jump, _hp_today)
check("heat pump: a day far off the model (a meter jump) is left out and the model fitted again without it",
      _m_jump["left_out"].get(_jump[-30]["d"]) == "outlier" and abs(_m_jump["coef"][1] - _hpm["coef"][1]) < 0.02
      and heatpump.summary(_m_jump)["outlier_days"] == [_jump[-30]["d"]])
_pts_jump = heatpump.points(_jump, _hp_today, left_out=_m_jump["left_out"])
check("heat pump: the chart marks the left-out day, the memory table leaves it out",
      any(len(p) == 4 and p[3] == "outlier" and p[1] == 40.0 for p in _pts_jump)
      and sum(c["days"] for c in heatpump.classes(_m_jump, _jump, _hp_today)) == sum(c["days"] for c in heatpump.classes(_hpm, _hpj, _hp_today)) - 1)
_ind = {int(datetime(2026, 10, 12, h, tzinfo=_tzA).timestamp()): 22.0 - h * 0.02 for h in range(24)}
_ind[int(datetime(2026, 10, 13, 0, tzinfo=_tzA).timestamp())] = 21.5
_rows_i = heatpump.build_rows(_date(2026, 10, 12), _date(2026, 10, 12), _tzA, _e_hourly, _t_hourly, indoor=_ind)
check("heat pump: the rows get the indoor day mean and its change from midnight to midnight",
      abs(_rows_i[0]["ti"] - 21.77) < 0.01 and _rows_i[0]["tid"] == -0.5)
_warm_out = {h: v + 12.0 for h, v in _hout.items()}
check("house: summer hours (outdoor above 15 degC) don't teach the cooling rate",
      heatpump.fit_thermal({h: v + 12.0 for h, v in _hin.items()}, _warm_out, _hheat) is None)
_rt5 = heatpump_runtime.HeatPumpRuntime()
_rt5.merge(_hpj[-12:], _hp_today)
_rt5.thermal = _th_fixed
_, _a5, _ = _rt5.compute("separate", _now_hp, _tzA, _h0, 121, _weather, {}, 6, setpoint=21.0, indoor=21.0, hourly_weather=_calm)
check("house runtime: while learning no 'heat held' (it leans on the kWh per degree colder)",
      _a5["state"] == "learning" and (_a5.get("thermal") is None or _a5["thermal"]["kwh_per_degree"] is None))
# 2026.10.17 (also): the thermostat's heat demand
check("heat pump: heat demand from a climate entity (hvac_action, else indoor below wanted)",
      heatpump.climate_demand("heat", {"hvac_action": "heating"}) is True
      and heatpump.climate_demand("heat", {"hvac_action": "idle"}) is False
      and heatpump.climate_demand("heat", {"current_temperature": 20.4, "temperature": 21}) is True
      and heatpump.climate_demand("heat", {"current_temperature": 21.1, "temperature": 16}) is False
      and heatpump.climate_demand("off", {}) is False and heatpump.climate_demand("unavailable", {}) is None
      and heatpump.climate_demand("heat", {}) is None)
_d0 = int(datetime(2026, 10, 11, 0, 0, tzinfo=_tzA).timestamp())
_chg = [(_d0 - 5 * 3600, False), (_d0 + 6 * 3600, True), (_d0 + 9 * 3600, False), (_d0 + 30 * 3600, True), (_d0 + 31 * 3600, False)]
_dh = heatpump.demand_hours(_chg, _d0 - 5 * 3600, _d0 + 48 * 3600, _tzA)
check("heat pump: heat demand hours per day from the thermostat's history (only whole days)",
      _dh == {"2026-10-11": 3.0, "2026-10-12": 1.0})
_nod = [dict(r) for r in _hpj]
for r in _nod[-12:]:
    r.update({"t": 10.0, "e": 0.3, "dem": 0.0})
_m_nod = heatpump.fit(_nod, _hp_today)
check("heat pump: cool days without heat demand (warm house, a holiday at 16 degC) are left out",
      heatpump.summary(_m_nod)["no_demand_days"] == 12 and abs(_m_nod["coef"][1] - _hpm["coef"][1]) < 0.03)
_dem_ok = [dict(r) for r in _nod]
for r in _dem_ok[-12:]:
    r["dem"] = 9.0
check("heat pump: a day with heat demand counts", heatpump.summary(heatpump.fit(_dem_ok, _hp_today))["no_demand_days"] == 0)
check("house: thermostat at 16 degC on holiday (outside its usual 20.5..21.6) -> the wanted temperature is the reference",
      heatpump.house_effect(_th_fixed, _hpm, 21.1, 16.0, _calm, _usual20)["reference"] == "wanted"
      and heatpump.house_effect(_th_fixed, _hpm, 21.1, 16.0, _calm, _usual20)["kind"] == "surplus"
      and heatpump.house_effect(_th_fixed, _hpm, 21.1, 21.0, _calm, _usual20)["reference"] == "usual")
_hol = [dict(r) for r in _hpj]
for r in _hol[-30:]:
    r["sp"] = 21.0
for r in _hol[-5:]:
    r["sp"] = 16.0
_hd_hol = heatpump.heating_dates(_hpm, _hol)
check("house: holiday days (thermostat clearly lower) don't make the usual indoor temperature",
      not any(r["d"] in _hd_hol for r in _hol[-5:]) and any(r["d"] in _hd_hol for r in _hol[-30:-5]))
_rt6 = heatpump_runtime.HeatPumpRuntime()
_rt6.merge(_hpj, _hp_today)
_rt6.sample(datetime(2026, 10, 13, 10, 0, tzinfo=_tzA), _tzA, t_out=8.0, demand=True)
_rt6.sample(datetime(2026, 10, 13, 16, 0, tzinfo=_tzA), _tzA, t_out=8.0, demand=False)
_rt6.sample(datetime(2026, 10, 13, 22, 0, tzinfo=_tzA), _tzA, t_out=8.0, demand=False)
_rt6.sample(datetime(2026, 10, 14, 0, 5, tzinfo=_tzA), _tzA, t_out=8.0)
check("heat pump runtime: the live heat demand goes into the day's journal row at midnight",
      next(r for r in _rt6.journal if r["d"] == "2026-10-13").get("dem") == 8.0)
_rt6.set_demand({"2026-10-13": 5.5})
check("heat pump runtime: the thermostat's history sets the demand hours",
      next(r for r in _rt6.journal if r["d"] == "2026-10-13")["dem"] == 5.5)
# 2026.10.17 (also): the thermostat's current temperature as the indoor temperature
_s0 = int(datetime(2026, 10, 12, 10, 0, tzinfo=_tzA).timestamp())
_hm = heatpump.step_hourly_means([(_s0 - 600, 21.0), (_s0 + 1800, 22.0), (_s0 + 3600 + 1200, None)], _s0 - 3600, _s0 + 3 * 3600)
check("house: hourly means from a thermostat's temperature changes (time-weighted, gaps left out)",
      _hm.get(_s0) == 21.5 and _s0 + 3600 not in _hm and _s0 - 3600 not in _hm)
_rt7 = heatpump_runtime.HeatPumpRuntime()
for _mi, _v in ((0, 21.0), (20, 21.2), (40, 21.4), (61, 21.6)):
    _rt7.sample(datetime(2026, 10, 13, 10, 0, tzinfo=_tzA) + timedelta(minutes=_mi), _tzA, indoor=_v)
_h10 = int(datetime(2026, 10, 13, 10, 0, tzinfo=_tzA).timestamp())
check("heat pump runtime: the indoor temperature is recorded per hour live",
      _rt7.indoor_series() == {_h10: 21.2})
_rt7.add_indoor_hours({_h10: 19.0, _h10 - 3600: 20.5, _h10 - 90 * 86400: 18.0}, _h10 + 7200)
check("heat pump runtime: the thermostat's history fills hours, what was recorded live stays, old hours go",
      _rt7.indoor_series() == {_h10: 21.2, _h10 - 3600: 20.5})
_rt7.set_demand({"2026-10-10": 2.5})
_rt7.merge([{"d": "2026-10-10", "e": 3.0, "t": 9.0}], _hp_today)
check("heat pump runtime: demand hours read before the day's row arrives are applied when it does",
      _rt7.journal[0].get("dem") == 2.5)
# 2026.10.17 (also): heat loss by indoor - outdoor, the wanted temperature from the thermostat's history
_rti = _rnd.Random(11)
_tij = []
for r in _hp_journal(days=300, noise=0.3):
    r = dict(r)
    ti = round(21.0 + _rti.uniform(-1.5, 1.5), 2)
    r["ti"] = ti
    _tij.append(r)
_teff_ti = heatpump.effective_temps(_tij)
for r in _tij:
    hdd = max(0.0, 15.5 + (r["ti"] - 21.0) - _teff_ti[r["d"]])
    r["e"] = round(max(3.1 + 0.92 * hdd + 0.03 * r["w"] * hdd - 0.35 * r["s"] * (1 if hdd > 0 else 0) + _rti.gauss(0, 0.3), 0.2), 3)
_m_ti = heatpump.fit(_tij, _hp_today)
_s_ti = heatpump.summary(_m_ti)
check("heat pump: with the indoor temperature the loss follows indoor - outdoor (kWh per degree, balance at the usual indoor temperature)",
      _m_ti["use"]["ti"] and abs(_s_ti["kwh_per_degree_day"] - 0.92) < 0.06 and abs(_s_ti["indoor_ref_c"] - 21.0) < 0.3
      and abs((_s_ti["balance_temp_c"] - (_s_ti["indoor_ref_c"] - 21.0)) - 15.5) <= 0.5)
_cold_row = {"w": 4.0, "s": 2.0, "ti": 21.0}
# 2026.10.38: the indoor reference from the cool days - a summer-warm house doesn't set it
_tij_summer = [dict(r, ti=25.0) if _teff_ti[r["d"]] >= 15.0 else r for r in _tij]
_s_ti_summer = heatpump.summary(heatpump.fit(_tij_summer, _hp_today))
check("heat pump: the indoor reference comes from the cool days, not the warm summer house",
      abs(_s_ti_summer["indoor_ref_c"] - 21.0) < 0.3)
_warm_row = dict(_cold_row, ti=22.0)
_d_cost = heatpump.predict_row(_m_ti, _warm_row, 5.0) - heatpump.predict_row(_m_ti, _cold_row, 5.0)
check("heat pump: a degree warmer inside costs about the kWh per degree (+ wind) on a cold day",
      abs(_d_cost - (_s_ti["kwh_per_degree_day"] + (_s_ti["wind_kwh_per_ms_degree"] or 0) * 4.0)) < 0.05)
check("heat pump: without indoor temperatures on most days the old balance temperature stays", not _hpm["use"].get("ti"))
_ei = [dict(r) for r in _tij]
for r in _ei[-20:]:
    r["sp"] = 21.0
_exp = heatpump.expected_indoor(_m_ti, _ei, _hp_today, 21.0)
_exp_hol = heatpump.expected_indoor(_m_ti, _ei, _hp_today, 16.0)
check("heat pump: the coming days keep the usual indoor temperature, moved with the thermostat (a holiday at 16 degC)",
      _exp is not None and 19.5 < _exp < 22.5 and abs((_exp - _exp_hol) - 5.0) < 0.01
      and heatpump.expected_indoor(_hpm, _hpj, _hp_today, 21.0) is None)
_fd_hol = heatpump.forecast_days(_m_ti, _ei, {"2026-10-13": {"t": 5.0, "w": 4.0}}, [_hp_today], None, None, 16.0, 1.0, _exp_hol)
_fd_home = heatpump.forecast_days(_m_ti, _ei, {"2026-10-13": {"t": 5.0, "w": 4.0}}, [_hp_today], None, None, 21.0, 1.0, _exp)
check("heat pump: on holiday at 16 degC the forecast is about 5 degree-days lower",
      abs((_fd_home[0]["kwh"] - _fd_hol[0]["kwh"]) - 5 * (_s_ti["kwh_per_degree_day"] + (_s_ti["wind_kwh_per_ms_degree"] or 0) * 4.0)) < 0.3)
_hh = {int(datetime(2026, 10, 12, h, tzinfo=_tzA).timestamp()): 20.0 + (1.0 if h >= 18 else 0.0) for h in range(24)}
check("heat pump: day means from hourly values (whole days only)",
      heatpump.daily_means(_hh, _tzA) == {"2026-10-12": 20.25} and heatpump.daily_means({k: v for k, v in list(_hh.items())[:10]}, _tzA) == {})
_rt8 = heatpump_runtime.HeatPumpRuntime()
_rt8.set_setpoints({"2026-10-10": 20.6})
_rt8.merge([{"d": "2026-10-10", "e": 3.0, "t": 9.0}], _hp_today)
check("heat pump runtime: the thermostat's wanted temperature per day from its history goes into the rows",
      _rt8.journal[0].get("sp") == 20.6)
# 2026.10.17 (also): the house hour by hour (heatpump_house)
heatpump_house = _load("heatpump_house")
_hh = heatpump_house


def _hh_house(days=60, seed=3, sun_scale=1.0):
    rnd = _rnd.Random(seed)
    true = {"a": 0.03, "k": 0.02, "g": 0.12, "kw": 0.001, "ks": 0.08 * sun_scale, "tau": 3.0}
    prof = [20.5] * 24
    for hh_ in range(18, 23):
        prof[hh_] = 21.5
    start = int(datetime(2026, 10, 16, tzinfo=_tzA).timestamp())
    ind, out, heat, wnd, sn, cop = {}, {}, {}, {}, {}, {}
    t, hist, w = 20.5, [0.0] * 11, _hh.kernel(3.0)
    for i in range(days * 24):
        h = start + i * 3600
        lt = datetime.fromtimestamp(h, _tzA)
        day = i // 24
        tout = 4 + 4 * _m.sin(day * 0.5) + 3 * _m.sin((lt.hour - 9) / 24 * 2 * _m.pi) + rnd.gauss(0, 0.5)
        wd = abs(rnd.gauss(3, 2))
        s = max(0.0, 2.5 * _m.sin((lt.hour - 7) / 10 * _m.pi)) * (0.3 + 0.7 * rnd.random()) if 7 <= lt.hour <= 17 else 0.0
        tgt = prof[lt.hour]
        prev = sum(w[j] * hist[-j] for j in range(1, 12))
        loss = true["k"] * (tgt - tout) + true["kw"] * wd * (tgt - tout) - true["ks"] * s - true["a"]
        q = max(0.0, min((loss + 0.3 * (tgt - t) - true["g"] * prev) / (true["g"] * w[0]), 4.0))
        q = max(0.0, q * (1 + rnd.gauss(0, 0.1)))
        c = 3.5 + 0.08 * tout
        ind[h], out[h], wnd[h], sn[h] = round(t + rnd.gauss(0, 0.03), 2), round(tout, 2), round(wd, 2), round(s, 3)
        heat[h], cop[h] = round(q / c, 3), round(c + rnd.gauss(0, 0.1), 2)
        lag = w[0] * q + prev
        d = t - tout
        t = t + true["a"] - true["k"] * d - true["kw"] * wd * d + true["ks"] * s + true["g"] * lag + rnd.gauss(0, 0.02)
        hist = (hist + [q])[-11:]
    return ind, out, heat, wnd, sn, cop, prof


_hi, _ho, _hq, _hw, _hs, _hc, _hprof = _hh_house()
_hcop = _hh.fit_cop(_hc, _ho, _hq)
check("house hourly: the COP by the outdoor temperature from the COP sensor",
      _hcop is not None and abs(_hcop["c0"] - 3.5) < 0.1 and abs(_hcop["c1"] - 0.08) < 0.01
      and _hh.cop_at(_hcop, 100) == _hh.COP_MAX and _hh.cop_at(None, 5) == 1.0)
# 2026.10.38: a COP sensor reads 0 while off - an hour it ran for part of has a diluted mean;
# with the hourly minimum only whole hours count
_hc_part = {h: (c * 0.45 if i % 2 else c) for i, (h, c) in enumerate(sorted(_hc.items()))}
_hmin = {h: (0.0 if i % 2 else c) for i, (h, c) in enumerate(sorted(_hc.items()))}
_hcop_d = _hh.fit_cop(_hc_part, _ho, _hq)
_hcop_w = _hh.fit_cop(_hc_part, _ho, _hq, _hmin)
check("house hourly: with the COP minimum the diluted part hours are left out",
      _hcop_w is not None and abs(_hcop_w["c0"] - 3.5) < 0.15 and _hcop_d is not None and _hcop_d["c0"] < 3.0
      and _hh.fit_cop(_hc_part, _ho, _hq, {h: 0.0 for h in _hc}) is None)
_hfit = _hh.fit_house(_hi, _ho, _hq, _hw, _hs, None, _hcop)
check("house hourly: cooling, heating per kWh of heat (with the floor's delay), wind and sun learned",
      _hfit is not None and abs(_hfit["k"] - 0.02) < 0.003 and abs(_hfit["g"] - 0.12) < 0.015
      and _hfit["tau"] == 3.0 and abs(_hfit["ks"] - 0.08) < 0.015 and _hfit["thermal"])
_hday = _date(2026, 12, 15)
_hlearn = _hh.learn(_hi, _ho, _hq, _hw, _hs, None, _hc, _tzA, _hday, _hprof, [1 / 24] * 24)
_hrev = _hlearn["review"]
check("house hourly: the self-check on the newest 14 heating days (fitted on the days before) passes against a flat pattern",
      _hrev["days"] == 14 and _hrev["passed"] and _hrev["hour_error_kwh"] < 0.9 * _hrev["pattern_error_kwh"]
      and _hrev["temp_error_c"] < 0.3)
_hfew = _hh.learn({h: v for h, v in _hi.items() if h > max(_hi) - 9 * 86400}, _ho, _hq, _hw, _hs, None, _hc, _tzA, _hday, _hprof, [1 / 24] * 24)
check("house hourly: with too few test days the self-check doesn't pass - shadow, not used",
      _hfew["review"]["days"] < _hh.MIN_TEST_DAYS and not _hfew["review"]["passed"]
      and _hh.stage_of(None, None, True) == "learning" and _hh.stage_of(_hfit, {"passed": False}, True) == "shadow"
      and _hh.stage_of(_hfit, {"passed": True}, False) == "used" and _hh.stage_of(_hfit, {"passed": True}, True) == "steering")
# 2026.11.12: the self-check cross-validated (3 groups, each checked with a model that never saw
# its days) plus a drift guard on the newest days
check("house self-check: cross-validated over 3 groups, the newest days checked on their own too - no drift",
      _hrev.get("method") == "cross" and _hrev.get("folds") == 3 and _hrev["recent"] is not None
      and _hrev["recent"]["days"] == _hh.RECENT_DAYS and not _hrev["recent"]["drift"])
# early in the season: 18 days of history - before the newest 14 heating days too few hours to fit
# on (the old chronological check had nothing), cross-validated there are
_hearly = {h: v for h, v in _hi.items() if h > max(_hi) - 18 * 86400}
_hrev_e = _hh.learn(_hearly, _ho, _hq, _hw, _hs, None, _hc, _tzA, _hday, _hprof, [1 / 24] * 24)["review"]
check("house self-check: early in the season (18 days) cross-validation still judges - and passes",
      _hrev_e["days"] >= _hh.MIN_TEST_DAYS and _hrev_e["passed"] and _hrev_e["hour_error_kwh"] is not None)
# the house changes on the newest days (the heat pump's heat lands 10 hours later than measured):
# the model of the days before plays them clearly worse - not used
_hlast = max(_hi) - 4 * 86400
_hq_drift = {h: (_hq.get(h - 10 * 3600, 0.0) if h > _hlast else q) for h, q in _hq.items()}
_hrev_d = _hh.learn(_hi, _ho, _hq_drift, _hw, _hs, None, _hc, _tzA, _hday, _hprof, [1 / 24] * 24)["review"]
check("house self-check: the newest days run clearly worse - the drift guard stops it",
      _hrev_d["recent"] is not None and _hrev_d["recent"]["drift"] and not _hrev_d["passed"])
_h0h = int(datetime(2026, 12, 15, 8, tzinfo=_tzA).timestamp())
_hin = [(2 + 3 * _m.sin((datetime.fromtimestamp(_h0h + i * 3600, _tzA).hour - 9) / 24 * 2 * _m.pi), 3.0, 0.0) for i in range(48)]
_htg = _hh.targets(_hprof, None, _h0h, 48, _tzA)
_ht, _hqq = _hh.simulate(_hfit, 20.5, _hin, _htg, [0.5] * 11, _hcop)
check("house hourly: the emulated heat pump keeps the house near its usual temperature (and heats more for the evening)",
      len(_ht) == 49 and len(_hqq) == 48 and max(abs(a - b) for a, b in zip(_ht[24:48], _htg[24:48])) < 1.1 and max(_hqq[8:16]) >= max(_hqq[16:24])
      and all(0 <= q <= _hfit["qmax"] for q in _hqq))
_hcold, _ = _hh.simulate(_hfit, 21.0, [(0.0, 0.0, 0.0)] * 24, None, [0.0] * 11, _hcop, fixed_q=[0.0] * 24)
check("house hourly: without heating the house cools", _hcold[-1] < 21.0 - 2.0)
check("house hourly: the targets follow the usual profile, moved to the expected level (a holiday)",
      _hh.targets(_hprof, 16.0, _h0h, 24, _tzA)[10] == round(21.5 - (sum(_hprof) / 24 - 16.0), 2)
      and _hh.targets(None, None, _h0h, 3, _tzA, 20.0) == [20.0] * 3 and _hh.targets(None, None, _h0h, 3, _tzA) is None)
_htot = [0.5] * 60
_hre = _hh.reshape(_htot, _hqq, 0.1, _h0h, _tzA, [])
check("house hourly: the planning's hours placed by the simulation, each day's kWh kept (a day past it untouched)",
      abs(sum(_hre[:16]) - sum(_htot[:16])) < 0.01 and abs(sum(_hre[16:40]) - sum(_htot[16:40])) < 0.01
      and _hre[40:] == _htot[40:] and _hre[:16] != _htot[:16])
_hbuy = [0.40 if 17 <= datetime.fromtimestamp(_h0h + i * 3600, _tzA).hour <= 22 else
         (0.10 if 11 <= datetime.fromtimestamp(_h0h + i * 3600, _tzA).hour <= 15 else 0.25) for i in range(36)]
_hadv = _hh.preheat_advice(_hfit, _hcop, 20.5, _hin, _htg, [0.5] * 11, _hbuy, [b * 0.8 for b in _hbuy], [0.0] * 36)
check("house hourly: preheating advised in the cheap afternoon before the expensive evening",
      _hadv is not None and 11 <= datetime.fromtimestamp(_h0h + _hadv["start"] * 3600, _tzA).hour <= 15
      and _hadv["saving"] >= _hh.MIN_SAVING and _hadv["extra_kwh"] > 0)
check("house hourly: flat prices -> no advice; too few prices -> none",
      _hh.preheat_advice(_hfit, _hcop, 20.5, _hin, _htg, [0.5] * 11, [0.25] * 36, [0.2] * 36, [0.0] * 36) is None
      and _hh.preheat_advice(_hfit, _hcop, 20.5, _hin, _htg, [0.5] * 11, _hbuy[:6], _hbuy[:6], []) is None)
_hds = int(datetime(2026, 12, 15, tzinfo=_tzA).timestamp())
check("house hourly: hourly prices from quarter-hour prices",
      _hh.hourly_prices([0.1, 0.2, 0.3, 0.4] * 48, 96, _hds, _hds + 3600, 3) == [0.25, 0.25, 0.25]
      and len(_hh.hourly_prices([0.1] * 96, 96, _hds, _hds + 20 * 3600, 10)) == 4)
# runtime
_rt9 = heatpump_runtime.HeatPumpRuntime()
_rt9.merge(_hpj, _hp_today)
_rt9.house = {"model": _hfit, "cop": _hcop, "review": dict(_hrev), "day": "2026-10-13"}
_hw9 = [(_hin[i % 48][0], 3.0, 0.0) for i in range(121)]
_buy9 = [0.40 if 17 <= datetime.fromtimestamp(_h0 + i * 3600, _tzA).hour <= 22 else
         (0.10 if 11 <= datetime.fromtimestamp(_h0 + i * 3600, _tzA).hour <= 15 else 0.25) for i in range(36)]
_t9p, _a9p, _ = _rt9.compute("separate", _now_hp, _tzA, _h0, 121, _weather, {}, 6, setpoint=20.5, indoor=20.6, hourly_weather=_hw9)
_rt9.house["review"]["passed"] = False
_t9s, _a9s, _ = _rt9.compute("separate", _now_hp, _tzA, _h0, 121, _weather, {}, 6, setpoint=20.5, indoor=20.6, hourly_weather=_hw9)
check("house runtime: passed -> 'used', the planning's hours placed by the simulation (same total); not passed -> 'shadow', the pattern",
      _a9p["house_model"]["stage"] == "used" and _a9s["house_model"]["stage"] == "shadow"
      and abs(sum(_t9p) - sum(_t9s)) < 0.05 and _t9p != _t9s
      and len(_a9s["house_model"]["forecast"]["temps"]) == 49)
_rt9.house["review"]["passed"] = True
_sched9 = _hh.day_night(21.0, 19.0, 7, 22, _h0, 48, _tzA)
_t9a, _a9a, _ = _rt9.compute("separate", _now_hp, _tzA, _h0, 121, _weather, {}, 6, setpoint=20.5, indoor=20.6,
                             hourly_weather=_hw9, prices={"buy": _buy9, "sell": _buy9, "surplus": []}, steering=True,
                             schedule=_sched9, buffer_delta=1.0)
_hm9 = _a9a["house_model"]
check("house runtime: steering - the day/night temperatures with the buffer plan on top (warmer in the cheap afternoon)",
      _hm9["stage"] == "steering" and (_hm9["plan"]["boost"] or _hm9["plan"]["dip"])
      and _hm9["plan"]["saving"] >= _hh.MIN_SAVING
      and _hm9["setpoint_now"] == _sched9[0] + _hm9["plan"]["offset_now"]
      and max(_hm9["forecast"]["target"]) <= 22.0 and min(_hm9["forecast"]["target"]) >= 18.0)
_rt9.house["review"]["passed"] = False
_, _a9n, _ = _rt9.compute("separate", _now_hp, _tzA, _h0, 121, _weather, {}, 6, setpoint=20.5, indoor=20.6,
                          hourly_weather=_hw9, prices={"buy": _buy9, "sell": _buy9, "surplus": []}, steering=True,
                          schedule=_sched9, buffer_delta=1.0)
check("house runtime: steering before the self-check passed - only the plain day/night temperatures, no buffer",
      _a9n["house_model"]["stage"] == "shadow" and "plan" not in _a9n["house_model"]
      and _a9n["house_model"]["setpoint_now"] == _sched9[0])
_rt9.house["review"]["passed"] = True
_, _a9off, _ = _rt9.compute("separate", _now_hp, _tzA, _h0, 121, _weather, {}, 6, setpoint=20.5, indoor=20.6,
                            hourly_weather=_hw9, hourly_model=False)
check("house runtime: step 1 off -> no hour-by-hour model at all", "house_model" not in _a9off)
check("house hourly: day/night temperatures per hour (also with the night past midnight)",
      _hh.day_night(21, 18, 7, 22, _hds, 24, _tzA)[6:8] == [18, 21] and _hh.day_night(21, 18, 7, 22, _hds, 24, _tzA)[22] == 18
      and _hh.day_night(21, 18, 22, 6, _hds, 24, _tzA)[23] == 21 and _hh.day_night(21, 18, 22, 6, _hds, 24, _tzA)[12] == 18)
_hbase = _hh.day_night(21.0, 19.0, 7, 22, _h0h, 48, _tzA)
_hplan = _hh.plan_buffer(_hfit, _hcop, 20.5, _hin, _hbase, [0.5] * 11, _hbuy, _hbuy, [0.0] * 36, 1.0)
check("house hourly: the buffer plan - warmer before the expensive evening, cooler in it, within the range",
      _hplan["boost"] is not None and _hplan["dip"] is not None
      and 17 <= datetime.fromtimestamp(_h0h + _hplan["dip"]["start"] * 3600, _tzA).hour <= 22
      and set(_hplan["offsets"]) <= {-1.0, 0.0, 1.0} and _hplan["saving"] >= 2 * _hh.MIN_SAVING)
check("house hourly: no range or flat prices -> no buffering",
      _hh.plan_buffer(_hfit, _hcop, 20.5, _hin, _hbase, [0.5] * 11, _hbuy, _hbuy, [], 0.0) is None
      and _hh.plan_buffer(_hfit, _hcop, 20.5, _hin, _hbase, [0.5] * 11, [0.25] * 36, [0.2] * 36, [], 1.0)["saving"] == 0.0)
_rt10 = heatpump_runtime.HeatPumpRuntime()
for _mi, _kwh in ((0, 100.0), (30, 100.4), (61, 100.9), (125, 101.5), (250, 102.0)):
    _rt10.sample(datetime(2026, 10, 13, 10, 0, tzinfo=_tzA) + timedelta(minutes=_mi), _tzA, heat_kwh=_kwh)
check("heat pump runtime: the heating meter's rise per hour recorded live (an hour skipped is left out)",
      _rt10.heat_hist == {str(_h10): 0.9, str(_h10 + 3600): 0.6})
# 2026.10.18: the night limit (22:00-07:00)
check("night limit: 22:00-07:00 is night, by the quarter from today's midnight (tomorrow too)",
      forecasting.unit_is_night(88) and forecasting.unit_is_night(27) and not forecasting.unit_is_night(28)
      and not forecasting.unit_is_night(87) and forecasting.unit_is_night(96 + 10) and not forecasting.unit_is_night(96 + 40)
      and forecasting.night_share([86, 87, 88, 89]) == 0.5)
_nl_now = datetime(2026, 10, 18, 12, 0)
_nl_net = [0.0] * 48
_nl_day = forecasting.grid_charge_rates(_nl_net, _nl_now, 6.0, 10.0, 192)
_nl = forecasting.grid_charge_rates(_nl_net, _nl_now, 6.0, 10.0, 192, night_kw=2.0)
check("night limit: charge rates use the night speed at night only",
      _nl[56] == _nl_day[56] == 1.5 and _nl[90] == 0.5 and _nl[96 + 20] == 0.5 and _nl[96 + 30] == 1.5)
check("night limit: a night speed above the battery's max is capped; 0 means no charging at night",
      forecasting.grid_charge_rates(_nl_net, _nl_now, 6.0, 4.0, 192, night_kw=9.0)[90] == 1.0
      and forecasting.grid_charge_rates(_nl_net, _nl_now, 6.0, 10.0, 192, night_kw=0.0)[90] == 0.0)
_nl_calls = []


def _nl_compute(start, end):
    def compute(kw):
        _nl_calls.append(kw)
        return {"active": True, "discharge_start_unit": start, "discharge_end_unit": end, "kw": kw}
    return compute


_nl_p = forecasting.night_discharge_plan(_nl_compute(90, 98), 8.0, 3.0)
check("night limit: a sale at night is worked out again at the night speed",
      _nl_p["kw"] == 3.0 and _nl_p.get("night_limited") and _nl_calls == [8.0, 3.0])
_nl_calls.clear()
_nl_p2 = forecasting.night_discharge_plan(_nl_compute(70, 78), 8.0, 3.0)
check("night limit: a sale in the evening keeps the day speed; no limit -> nothing changes",
      _nl_p2["kw"] == 8.0 and _nl_calls == [8.0]
      and forecasting.night_discharge_plan(_nl_compute(90, 98), 8.0, None)["kw"] == 8.0)
_nl_calls.clear()
_nl_mix = forecasting.night_discharge_plan(_nl_compute(24, 32), 8.0, 3.0)
check("night limit: a sale across 07:00 is worked out at the average of its night and day quarters (what is really sent)",
      _nl_mix["kw"] == 5.5 and _nl_mix["night_share"] == 0.5 and _nl_mix["speed_kw"] == 5.5 and _nl_calls == [8.0, 5.5])


def _nl_moving(kw):
    # a slower speed needs a longer window that starts earlier (into the night)
    n = int(round(24 / kw))
    return {"active": True, "discharge_start_unit": 30 - n, "discharge_end_unit": 30, "kw": kw}


_nl_mv = forecasting.night_discharge_plan(_nl_moving, 8.0, 2.0)
_nl_units = list(range(_nl_mv["discharge_start_unit"], _nl_mv["discharge_end_unit"]))
check("night limit: when the window moves with the speed it's repeated until it settles (energy = what's sent)",
      abs(_nl_mv["kw"] - (forecasting.night_share(_nl_units) * 2.0 + (1 - forecasting.night_share(_nl_units)) * 8.0)) < 1.0)
_nl_blocks = forecasting.night_discharge_plan(
    lambda kw: {"active": True, "blocks": [{"start_unit": 100, "end_unit": 104}], "kw": kw}, 8.0, 2.0)
check("night limit: a sale in blocks counts its blocks' quarters", _nl_blocks["kw"] == 2.0)
# 2026.10.19: a charge aims at the LOWEST point of the planning horizon (live dump 19-10 12:15: band dip 8.75 at
# 14:00, then 0.26 tomorrow 08:00, 1.53 the day after - it planned only the first, 3.25 kWh)
_lw_fc = [11.59, 11.89, 8.75, 9.94, 10.42, 9.46, 8.56, 7.42, 6.79, 6.22, 5.7, 5.12, 4.62, 4.13, 3.64, 3.14, 2.65, 2.11,
          1.52, 0.65, 0.26, 0.87, 1.82, 3.68, 6.15, 8.63, 10.63, 13.03, 14.79, 14.22, 13.25, 11.96, 11.16, 10.59, 10.05,
          9.51, 9.01, 8.51, 8.01, 7.51, 7.01, 6.45, 5.86, 4.93, 4.48, 4.51, 5.16, 6.58, 8.56, 10.53, 11.73, 12.83,
          12.59, 11.16, 10.2, 9.23, 8.66, 7.94, 7.4, 6.83, 6.33, 5.84, 5.35, 4.86, 4.37, 3.83, 3.26, 2.4, 1.9, 1.53,
          1.75, 2.51, 2.99]
_lw_price = ([0.19] * 52 + [0.18] * 8 + [0.25] * 24 + [0.21] * 12) + ([0.15] * 24 + [0.19] * 72)
_lw_rates = [0.0] * 48 + [1.75] * 144
_lw = plans.compute_low_charge_plan(None, 49, _lw_fc, datetime(2026, 10, 19, 12, 15), 7.0, 9.0, 1.0, 30.0, [0.6] * 73,
                                    _lw_price, 72, 10.62, high_threshold_kwh=31.5, floor_kwh=1.5, peak_kwh=max(_lw_fc),
                                    charge_rates=_lw_rates, charge_buffer_kwh=1.5, min_charge_units=2)
_lw_by = lambda deadline: sum(b["kwh"] for b in _lw["blocks"] if b["end_unit"] <= deadline)
check("lowest dip: the charge lifts the lowest point of the horizon (0.26 tomorrow 08:00) to 9 + 1.5, not just the first dip",
      _lw["active"] and _lw["lowest_kwh"] == 0.26 and _lw["horizon_target_kwh"] == 10.24
      and round(sum(b["kwh"] for b in _lw["blocks"]), 2) == 10.24)
check("lowest dip: the first dip's part before it (14:00), the rest in the cheapest quarters before the lowest point",
      _lw_by(60) >= 1.75 - 1e-6 and all(b["end_unit"] <= 48 + 4 * 21 for b in _lw["blocks"])
      and any(b["start_unit"] >= 96 for b in _lw["blocks"]))
_lw_after = [v + 10.24 if h > 20 else v for h, v in enumerate(_lw_fc)]
check("lowest dip: lifting it solves the later dips too (day after: 1.53 -> above 10.5)", min(_lw_after[21:]) >= 10.5)
# a sunny day that fills the battery between: what doesn't fit under 100% before it isn't bought before it
_sun_fc = [12.0, 9.5, 8.5, 10.0] + [20.0, 26.0, 29.5, 29.0, 22.0] + [15.0, 10.0, 6.0, 5.0, 6.0, 9.0, 12.0] + [12.0] * 8
_sun_rates = [1.75] * 96
_sun_price = [0.20] * 40 + [0.10] * 56
_sun = plans.compute_low_charge_plan(None, 0, _sun_fc, datetime(2026, 10, 19, 0, 0), 7.0, 9.0, 1.0, 30.0, [0.6] * 24,
                                     _sun_price, 72, 12.0, charge_buffer_kwh=1.5, charge_rates=_sun_rates,
                                     min_charge_units=2, peak_kwh=max(_sun_fc))
check("lowest dip: across a day that fills to 100 %, the later dip's part is bought after it (where it fits)",
      _sun["active"] and _sun["lowest_kwh"] == 5.0
      # before the full day only the first dip's own (minimum) block - as of 2026.11.46 it stops at what
      # keeps that dip at 9 + 1.5 (2.0 of its 3.5 kWh: the rest the sun would send to the grid); the
      # later dip's part after it (3.5 kWh, up to 2026.11.45 2.0)
      and sum(b["kwh"] for b in _sun["blocks"] if b["start_unit"] < 4 * 7) == 2.0
      and sum(b["kwh"] for b in _sun["blocks"] if b["start_unit"] >= 4 * 7) == 3.5)
# 2026.10.20: a fit that gave no model isn't tried again every cycle, only once an hour (or on new data)
_rf = heatpump_runtime.HeatPumpRuntime()
_rf.merge(_hpj[-5:], _hp_today)
_rf_calls = []
_rf_orig = heatpump.fit


def _rf_fit(*a, **k):
    _rf_calls.append(1)
    return _rf_orig(*a, **k)


heatpump_runtime.hp.fit = _rf_fit
try:
    _t0 = datetime(2026, 10, 13, 12, 0, tzinfo=_tzA).timestamp()
    _rf.refit(_hp_today, True, _t0)
    _rf.refit(_hp_today, True, _t0 + 30)
    _rf.refit(_hp_today, True, _t0 + 1800)
    _n_before = len(_rf_calls)
    _rf.refit(_hp_today, True, _t0 + 3700)
    _n_hour = len(_rf_calls)
    _rf.merge(_hpj[-6:-5], _hp_today)
    _rf.refit(_hp_today, True, _t0 + 3710)
    _n_new = len(_rf_calls)
    _rf2 = heatpump_runtime.HeatPumpRuntime()
    _rf2.merge(_hpj, _hp_today)
    _rf2.refit(_hp_today, True, _t0)
    _rf2.refit(_hp_today, True, _t0 + 30)
finally:
    heatpump_runtime.hp.fit = _rf_orig
check("heat pump: no model -> the fit is tried again after an hour (or new data), not every 30-second cycle",
      _rf.model is None and _n_before == 1 and _n_hour == 2 and _n_new == 3)
check("heat pump: with a model the fit runs once a day (or on new data)", _rf2.model is not None and len(_rf_calls) == 4)
_rt3_hp = heatpump_runtime.HeatPumpRuntime()
_rt3_hp.restore(_rt_hp.as_store())
check("heat pump runtime: the store round-trips", _rt3_hp.as_store() == _rt_hp.as_store())

# --- solar forecast formats (2026.10.21): Solcast detailedHourly and Helios Forecast quarters
from datetime import timezone as _tzmod
_tzH = _tzmod(timedelta(hours=2))
_sol_attrs = {"detailedHourly": [{"period_start": "2026-10-21T12:00:00+02:00", "pv_estimate": 1.5}]}
check("solar formats: Solcast detailedHourly is used as is",
      forecasting.solar_points_from_attributes(_sol_attrs) == _sol_attrs["detailedHourly"])
_hel = {"forecast": [
    {"datetime": "2026-10-21T12:00:00+02:00", "watts": 2000.0, "p10": None, "p90": None},
    {"datetime": "2026-10-21T12:15:00+02:00", "watts": 3000.0, "p10": None, "p90": None},
    {"datetime": datetime(2026, 10, 21, 12, 30, tzinfo=_tzH), "watts": 4000, "p10": 3500, "p90": 4500},
    {"datetime": "2026-10-21T12:45:00+02:00", "watts": 3000.0},
    {"datetime": "2026-10-21T13:00:00+02:00", "watts": 1000.0},
    {"datetime": "2026-10-21T13:15:00+02:00", "watts": None},
    {"datetime": "nonsense", "watts": 5.0},
]}
_hel_pts = forecasting.solar_points_from_attributes(_hel)
check("solar formats: Helios quarters (W) -> kWh per hour, a partial hour counts its average",
      _hel_pts == [{"period_start": "2026-10-21T12:00:00+02:00", "pv_estimate": 3.0},
                   {"period_start": "2026-10-21T13:00:00+02:00", "pv_estimate": 1.0}])
_hel_now = datetime(2026, 10, 21, 12, 40, tzinfo=_tzH)
check("solar formats: Helios points feed the hourly solar forecast",
      forecasting.build_solar_forecast(forecasting.merge_hourly_points([_hel_pts]), _hel_now, 3) == [3.0, 1.0, None])
check("solar formats: a sensor with neither attribute gives no points",
      forecasting.solar_points_from_attributes({"forecast": "x"}) == []
      and forecasting.solar_points_from_attributes({"forecast": [{"datetime": "2026-10-21T12:00:00+02:00", "soc": 50}]}) == []
      and forecasting.solar_points_from_attributes(None) == [])
_roof_b = forecasting.solar_points_from_attributes({"forecast": [
    {"datetime": "2026-10-21T12:00:00+02:00", "watts": 1000.0},
    {"datetime": "2026-10-21T14:00:00+02:00", "watts": 500.0},
]})
check("solar formats: two Helios roof planes (one sensor each) are added per hour",
      forecasting.build_solar_forecast(forecasting.merge_hourly_points([_hel_pts, _roof_b]), _hel_now, 3) == [4.0, 1.0, 0.5])
_day1 = [{"period_start": "2026-10-21T12:00:00+02:00", "pv_estimate": 1.0}, {"period_start": "2026-10-21T13:00:00+02:00", "pv_estimate": 2.0}]
_day2 = [{"period_start": "2026-10-22T12:00:00+02:00", "pv_estimate": 3.0}]
_dup = [{"period_start": "2026-10-21T12:00:00+02:00", "pv_estimate": 9.0}, {"period_start": "2026-10-21T12:00:00+02:00", "pv_estimate": 1.0}]
_m = forecasting.build_solar_forecast(forecasting.merge_hourly_points([_day1, _day2]), _hel_now, 25)
check("solar formats: Solcast day sensors still chain (each covers its own day)",
      _m[0] == 1.0 and _m[1] == 2.0 and _m[24] == 3.0 and _m[2] is None)
check("solar formats: a repeated hour within one sensor keeps its last value",
      forecasting.build_solar_forecast(forecasting.merge_hourly_points([_dup]), _hel_now, 1) == [1.0])

# --- forecast check (2026.10.22): accuracy.py / accuracy_runtime.py
accuracy = _load("accuracy")
accuracy_runtime = _load("accuracy_runtime")
_H = 3600
_t0 = 1_700_000_000 - (1_700_000_000 % 86400)          # a UTC midnight
_days_all = [(f"d{i}", list(range(_t0 + i * 86400, _t0 + (i + 1) * 86400, _H))) for i in range(140)]
_shape = [0.3] * 7 + [0.8] * 2 + [0.5] * 8 + [1.2] * 5 + [0.6] * 2   # 24 hours, 13.4 kWh/day
def _series(level_of_day):
    out = {}
    for i, (_, hours) in enumerate(_days_all):
        for j, e in enumerate(hours):
            out[e] = _shape[j] * level_of_day(i)
    return out
# usage steps from 1.0 to 1.3 on day 100 and stays there
_step = _series(lambda i: 1.3 if i >= 100 else 1.0)
_avg = [sum(accuracy.method_forecast(_step, h, 6, "average")) for _, h in _days_all[100:142]]
_lvl = [sum(accuracy.method_forecast(_step, h, 6, "level")) for _, h in _days_all[100:142]]
_real = sum(_shape) * 1.3
check("forecast check: after a step up the plain average lags for weeks",
      _avg[7] < _real * 0.9 and _avg[30] < _real * 0.99)
check("forecast check: the level method follows within a week and never overshoots",
      _avg[7] < _real * 0.85 and all(abs(v - _real) <= _real * 0.04 for v in _lvl[7:]) and max(_lvl) <= _real + 1e-6)
_lf_week1 = accuracy.level_factor(_step, _days_all[107][1][0], 6)
_lf_late = accuracy.level_factor(_step, _days_all[139][1][0], 6)
check("forecast check: the level factor fades to 1 as the average catches up",
      abs(_lf_week1 - 1.3 / ((5 * 1.0 + 1.3) / 6)) < 1e-6 and abs(_lf_late - 1.3 / ((3 + 39 * 1.3) / 42)) < 1e-6
      and _lf_late < 1.02)
_spike = _series(lambda i: 5.0 if i == 120 else 1.0)
check("forecast check: one odd week is limited to 1.25",
      accuracy.level_factor(_spike, _days_all[121][1][0], 6) == 1.25)
_bt = accuracy.backtest(_step, _days_all[84:140], 6)
check("forecast check: the backtest picks the level method after a lasting change",
      _bt["chosen"] == "level" and _bt["test_days"] == 56 and len(_bt["per_day"]) == 14
      and _bt["methods"]["level"]["mae"] < _bt["methods"]["average"]["mae"])
_flat = _series(lambda i: 1.0 + (0.05 if i % 7 == 3 else 0.0))
check("forecast check: with steady usage the plain average stays",
      accuracy.backtest(_flat, _days_all[84:140], 6)["chosen"] == "average")
check("forecast check: too few days -> the average stays",
      accuracy.backtest(_step, _days_all[130:140], 6)["chosen"] == "average")
# a short history (2026.10.38): only ~3 weeks of statistics - the average days still show,
# the level method skips the days it cannot make and is never chosen on them
_young_start = _days_all[119][1][0]
_young = {e: v for e, v in _step.items() if e >= _young_start}
_bt_y = accuracy.backtest(_young, _days_all[84:140], 6)
check("forecast check: a short history still shows the average days, level stays out",
      _bt_y["test_days"] > 0 and len(_bt_y["per_day"]) > 0 and _bt_y["chosen"] == "average"
      and _bt_y["methods"]["level"]["days"] == 0 and all("level" not in r and "average" in r for r in _bt_y["per_day"]))
# level only on the later days: counted on its own days, chosen only with MIN_TEST_DAYS of them
_mid_start = _days_all[96][1][0]
_mid = {e: v for e, v in _step.items() if e >= _mid_start}
_bt_m = accuracy.backtest(_mid, _days_all[84:140], 6)
check("forecast check: level counts on its own days, the average on all of them",
      _bt_m["methods"]["average"]["days"] > _bt_m["methods"]["level"]["days"] > 0)
_bt_m2 = accuracy.backtest(_mid, _days_all[126:140], 6)
check("forecast check: fewer than 14 level days -> no level choice",
      _bt_m2["methods"]["level"]["days"] < accuracy.MIN_TEST_DAYS and _bt_m2["chosen"] != "level")
_w = accuracy.week_weights("weighted", 6)
check("forecast check: recent weeks weigh more", _w == [6.0, 5.0, 4.0, 3.0, 2.0, 1.0] and accuracy.week_weights("average", 6) is None)
# the usage forecast with weights: week 1 = 2 kWh, weeks 2..3 = 1 kWh -> (2*3 + 1*2 + 1*1) / 6
_uf_now = datetime.fromtimestamp(_t0 + 120 * 86400 + 10 * _H)
_he = int(_uf_now.replace(minute=0, second=0, microsecond=0).timestamp())
_sums = {"m": {}}
_acc_v = 0.0
for _e in range(_he - 4 * 7 * 86400, _he + _H, _H):
    _wk = (_he - _e) // (7 * 86400)
    _sums["m"][_e] = _acc_v
    _acc_v += 2.0 if (_he - _e) % (7 * 86400) == 0 and _wk == 1 else 1.0
_sums["m"] = {e: v for e, v in _sums["m"].items()}
def _hour_val(e): return _sums["m"][e] - _sums["m"][e - _H]
_fc_w, _ = usage_forecast.compute_usage_forecast_from_consumption_detailed(_sums, ["m"], _uf_now, 1, 3, week_weights=[3.0, 2.0, 1.0])
_fc_a, _ = usage_forecast.compute_usage_forecast_from_consumption_detailed(_sums, ["m"], _uf_now, 1, 3)
_v = [_hour_val(_he - k * 7 * 86400) for k in (1, 2, 3)]
check("forecast check: the usage forecast takes week weights",
      abs(_fc_w[0] - round((_v[0] * 3 + _v[1] * 2 + _v[2]) / 6, 3)) < 1e-9 and abs(_fc_a[0] - round(sum(_v) / 3, 3)) < 1e-9)
# the buffer
check("forecast check: shortfall = worst running (usage above + solar below forecast)",
      accuracy.day_shortfall([1, 1, 1, 1], [1.5, 1.5, 0.5, 1], [0, 2, 2, 0], [0, 1.5, 2.5, 0]) == 1.5
      and accuracy.day_shortfall([None, 1, 1], [9, 0.5, 0.5], None, None) == 0.0
      and accuracy.day_shortfall([1, 1], [1, None], None, None) is None)
_needed = [1.0] * 20 + [5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.5, 14.0]   # 28 days
_adv = accuracy.buffer_advice(_needed, 10.0)
check("forecast check: advice = smallest whole % covering 95 % of the days",
      _adv["advice"] == 12 and _adv["coverage_manual"] == round(26 / 28 * 100) and _adv["coverage_advice"] == round(27 / 28 * 100))
check("forecast check: no advice before 14 days; limits 2..30 %",
      accuracy.buffer_advice([3.0] * 13, 10)["advice"] is None
      and accuracy.buffer_advice([0.0] * 20, 10)["advice"] == 2.0
      and accuracy.buffer_advice([50.0] * 20, 10)["advice"] == 30.0)
check("forecast check: the automatic buffer moves 2 %-points a day at most",
      accuracy.step_towards(10, 13) == 12 and accuracy.step_towards(12, 13) == 13 and accuracy.step_towards(10, 4) == 8)
# the runtime: snapshot, refresh, automatic buffer
_rt = accuracy_runtime.AccuracyRuntime()
_dh = _days_all[130][1]
_rt.snapshot("d130", _dh, _dh[0] + 2 * _H, [1.0] * 30, [0.5] * 30)
_rt.snapshot("d130", _dh, _dh[0] + 5 * _H, [9.0] * 30, [9.0] * 30)
_sn = _rt.snapshots["d130"]
check("forecast check: one snapshot a day, hours already past are empty",
      _sn["from"] == 2 and _sn["solar"][:3] == [None, None, 1.0] and len(_sn["usage"]) == 24)
for i in range(110, 140):
    h = _days_all[i][1]
    _rt.snapshots[f"d{i}"] = {"from": 0, "solar": [0.5] * 24, "usage": [_shape[j] for j in range(24)]}
_house = _series(lambda i: 1.1)          # 10 % above the snapshot's usage
_solar = {e: 0.5 for _, hs in _days_all for e in hs}
_changed = _rt.refresh(today_iso="d140", today_start=_t0 + 140 * 86400, base_series=_step, house_series=_house,
                       solar_series=_solar, test_days=_days_all[84:140], lookback_weeks=6, capacity_kwh=30.0, excluded=["ev"])
_res = _rt.result
check("forecast check: refresh picks the method, the level for today and the buffer days",
      _changed and _rt.method == "level" and abs(_rt.level - 1.3 / ((2 + 40 * 1.3) / 42)) < 1e-6 and len(_res["needed_pct"]) == 28
      and abs(_res["needed_pct"][0] - round(sum(_shape) * 0.1 / 30 * 100, 2)) < 0.01
      and _res["solar"]["per_day"][-1]["actual"] == 12.0 and _res["usage"]["excluded"] == ["ev"])
check("forecast check: usage factor only for the level method", _rt.usage_factor() == _rt.level
      and accuracy_runtime.AccuracyRuntime().usage_factor() == 1.0)
_b_off = _rt.buffer(10.0, False, "d140")
_b1 = _rt.buffer(1.0, True, "d140")
_b1b = _rt.buffer(1.0, True, "d140")
_b2 = _rt.buffer(1.0, True, "d141")
check("forecast check: automatic buffer starts at the number and steps once a day",
      _b_off["effective"] == 10.0 and _b_off["advice"] == 5 and _b1["effective"] == 3.0 and _b1b["effective"] == 3.0
      and _b2["effective"] == 5.0)
_rt2 = accuracy_runtime.AccuracyRuntime()
_rt2.restore(_rt.as_store())
check("forecast check: the store round-trips", _rt2.as_store() == _rt.as_store()
      and "needed_pct" not in _rt.attribute(_b2, "switch.x") and _rt.attribute(_b2, "switch.x")["buffer"]["switch"] == "switch.x")

# --- 2026.10.23: the heating kWh measured per hour on the indoor chart
_mk_rt = heatpump_runtime.HeatPumpRuntime()
_mk_h0 = 1_800_000_000 // 3600 * 3600
_mk_rt.heat_hist = {str(_mk_h0 - k * 3600): 0.1 * k for k in range(0, 30)}
_mk_out = _mk_rt._house_forecast(None, None, _mk_h0, 48, None, None, None, None, None, None, None, False, "heat", False)
check("indoor chart: the measured heating kWh of the last 24 complete hours",
      len(_mk_out["measured_kwh"]) == 24 and _mk_out["measured_kwh"][0][0] == _mk_h0 - 24 * 3600
      and _mk_out["measured_kwh"][-1] == [_mk_h0 - 3600, 0.1])

# --- floor control (2026.10.23): floor_control.py
floor_control = _load("floor_control")
fcm = floor_control
import random as _rnd
_rnd.seed(3)
_recs = []
for i in range(60):
    room = 20.0 + _rnd.uniform(-0.5, 0.5)
    tret = 24.0 + _rnd.uniform(0, 6)
    delta = 4.0
    p = 0.8 * ((tret + delta / 2) - room) * (1 + _rnd.uniform(-0.05, 0.05))   # U = 0.8 kW/degC
    _recs.append({"h": 1_800_000_000 + i * 3600, "run_s": 3000, "t_sup": tret + delta, "t_ret": tret, "t_room": room, "p_th": p})
_em = fcm.fit_emission(_recs)
check("floor: emission U, supply-return difference and power range learned",
      _em["ok"] and abs(_em["u"] - 0.8) < 0.05 and _em["delta"] == 4.0 and _em["p_min"] < _em["p_max"] and not _em["slab"])
check("floor: too few running hours -> not ok", not fcm.fit_emission(_recs[:20])["ok"])
check("floor: pump-off / short hours are left out",
      fcm.fit_emission([{**r, "run_s": 600} for r in _recs])["n"] == 0)
_slab_recs = [{**r, "t_slab": r["t_room"] + 2.0, "p_th": 1.2 * ((r["t_ret"] + 2) - (r["t_room"] + 2.0))} for r in _recs]
_es = fcm.fit_emission(_slab_recs, fcm.REF_SLAB)
check("floor: against the floor sensor the screed is the reference (2026.11.61: asked for, not by share of hours)",
      _es["slab"] and abs(_es["u"] - 1.2) < 0.01 and not fcm.fit_emission(_slab_recs)["slab"])
_sp = fcm.return_setpoint({"u": 0.8, "delta": 4.0}, 2.4, 20.0, 20.0, 35.0, 0.5)
check("floor: return setpoint for a power: room + P/U - delta/2, on the step, within limits",
      _sp == 21.0 and fcm.return_setpoint({"u": 0.8, "delta": 4.0}, 30.0, 20.0, 20.0, 35.0, 0.5) == 35.0
      and fcm.return_setpoint({"u": 0.8, "delta": 4.0}, 0.0, 22.0, 20.0, 35.0, 0.5) == 20.0
      and fcm.return_setpoint({}, 2.0, 20.0, 20.0, 35.0, 0.5) is None)
# the controller
_st = {}
_t = 1_800_000_000.0
_r = fcm.control_step(_st, _t, 2.0, 0.0, 20.0, 20.5, 1.5, 4.0)
check("floor: idle and nothing owed yet -> stays off", not _r["on"])
_ons = []
for k in range(1, 70):   # a minute apart, 2 kW planned, nothing delivered
    _r = fcm.control_step(_st, _t + 60 * k, 2.0, 0.0, 20.4, 20.5, 1.5, 4.0)   # (2026.11.73) in the band
    _ons.append(_r["on"])
_first_on = _ons.index(True) + 1 if True in _ons else None
# (2026.11.71) once START_DEBT_RUNS minimum runs are owed: 1.0 x 1.5 kW x 45 min = 1.13 kWh, 34 minutes at 2 kW
check("floor: starts once enough heat is owed (and the minimum off time - here the first start)",
      _first_on is not None and 33 <= _first_on <= 36 and _r["reason"] in ("heat_owed", "running"))
_t_on = _st["since"]
_r = fcm.control_step(_st, _t_on + 60, 0.0, 5.0, 20.6, 20.5, 1.5, 4.0)
check("floor: delivered more than owed, but the minimum run time holds it on", _r["on"])
for k in range(2, 50):
    _r = fcm.control_step(_st, _t_on + 60 * k, 0.0, 5.0, 20.6, 20.5, 1.5, 4.0)
check("floor: after the minimum run and nothing owed -> off", not _r["on"] and _st["since"] >= _t_on + fcm.MIN_RUN_S)
_st2 = {"on": True, "since": _t, "debt": 3.0, "last": _t, "hour": int(_t // 3600)}
_r = fcm.control_step(_st2, _t + 60, 2.0, 2.0, 22.1, 20.5, 1.5, 4.0)
check("floor: COMFORT_HARD too warm stops even within the minimum run", not _r["on"] and _r["reason"] == "too_warm")
_st3 = {"on": False, "since": _t, "debt": 0.0, "last": _t, "hour": int(_t // 3600)}
_r = fcm.control_step(_st3, _t + 400, 0.0, 0.0, 18.9, 20.5, 1.5, 4.0)
check("floor: COMFORT_HARD too cold starts even within the minimum off time", _r["on"] and _r["reason"] == "too_cold")
_st4 = {"on": True, "since": _t, "debt": 0.5, "last": _t, "hour": int(_t // 3600)}
_r = fcm.control_step(_st4, _t + 60, 1.0, 1.6, 20.0, 20.5, 1.5, 4.0)
check("floor: target power while on = plan + owed, within the heat pump's range",
      _r["on"] and abs(_r["p_target"] - min(max(1.0 + _r["debt"], 1.5), 4.0)) < 1e-6)
_st5 = {"on": False, "since": _t - 7200, "debt": 2.9, "last": _t - 60, "hour": int(_t // 3600) - 1}
fcm.control_step(_st5, _t + 1, 0.0, 0.0, 20.5, 20.5, 1.5, 4.0)
check("floor: at a new hour only a small rest of the heat owed carries over",
      _st5["debt"] <= 1.5 * fcm.MIN_RUN_S / 3600 * max(1.0, fcm.START_DEBT_RUNS) + 1e-6 and _st5["debt"] < 2.9)
# stages
check("floor: stages need the one before",
      fcm.effective_stage("full", False, False, False, True) == ("watch", ["emission"])
      and fcm.effective_stage("full", True, False, True, True) == ("setpoint", ["response"])
      and fcm.effective_stage("full", True, True, True, True) == ("full", [])
      and fcm.effective_stage("setpoint", True, True, True, True)[0] == "setpoint"
      and fcm.effective_stage("full", True, True, True, False)[0] == "watch"
      and fcm.effective_stage("watch", True, True, True, True)[0] == "watch")
# 30 running hours, 3 a night over 10 nights
_resp = [{"h": (d * 24 + 2 + k) * 3600, "run_s": 3000, "p_th": 2.0, "p_target": 2.2} for d in range(10) for k in range(3)]
check("floor: response check - the heat pump followed the target power",
      fcm.response_check(_resp, 0)["ok"] and not fcm.response_check(_resp, (8 * 24) * 3600)["ok"]
      and not fcm.response_check([{**r, "p_th": 1.0} for r in _resp], 0)["ok"]
      and fcm.response_check(_resp, None)["n"] == 0)
# 2026.11.44: the hours needed follow how steadily it followed - at least 8 over 3 separate periods, at most 24
def _resp_rows(errs, per_night=2):
    return [{"h": ((i // per_night) * 24 + 1 + i % per_night) * 3600, "run_s": 3000,
             "p_th": 3.3 * (1 + e), "p_target": 3.3} for i, e in enumerate(errs)]


_rs_steady = fcm.response_check(_resp_rows([0.06, 0.07, 0.01, 0.07, 0.05, 0.06, 0.02, 0.07]), 0)
_rs_few = fcm.response_check(_resp_rows([0.06, 0.07, 0.01, 0.07]), 0)
_rs_one_night = fcm.response_check(_resp_rows([0.05] * 10, per_night=10), 0)
_rs_wobbly = fcm.response_check(_resp_rows([0.05, 0.45, 0.10, 0.35, 0.02, 0.30, 0.15, 0.25, 0.05, 0.40]), 0)
check("floor response: steady hours over 4 nights pass after 8 hours (not 24)",
      _rs_steady["ok"] and _rs_steady["needed"] == fcm.RESPONSE_MIN_HOURS == 8 and _rs_steady["periods"] == 4)
check("floor response: 4 steady hours or one long night aren't enough - at least 8 hours from 3 separate periods",
      not _rs_few["ok"] and _rs_few["periods"] == 2
      and not _rs_one_night["ok"] and _rs_one_night["periods"] == 1 and _rs_one_night["n"] == 10)
_rs_bad = fcm.response_check(_resp_rows([0.25, 0.32, 0.20, 0.35, 0.28, 0.22, 0.31, 0.26]), 0)
check("floor response: a heat pump that follows unsteadily needs more hours (13; close to the 30 % limit 16; at most 24)",
      not _rs_wobbly["ok"] and _rs_wobbly["needed"] == 13 and _rs_wobbly["err"] <= fcm.RESPONSE_MAX_ERR
      and _rs_bad["needed"] == 16 and not _rs_bad["ok"])
# the runtime: pump settling, hourly records, store
_fr = fcm.FloorRuntime()
_h0 = 1_800_000_000 // 3600 * 3600
for m in range(0, 121):   # two hours, a sample a minute; pump runs from minute 5 to 100
    pump = 60.0 if 5 <= m < 100 else 0.0
    _fr.sample(_h0 + m * 60, {"pump": pump, "t_sup": 30.0 if pump else 45.0, "t_ret": 26.0 if pump else 44.0,
                              "t_room": 20.0, "t_slab": None, "p_th": 3.0 if pump else 0.0, "sp": 26.0}, 2.5 if pump else None, 2.0)
check("floor: one record per finished hour, only settled pump samples in the water temperatures",
      len(_fr.records) == 2 and _fr.records[0]["t_ret"] == 26.0 and _fr.records[0]["t_sup"] == 30.0
      and abs(_fr.records[0]["run_s"] - (60 - 15) * 60) <= 60 and abs(_fr.records[0]["th_kwh"] - 3.0 * 55 / 60) < 0.06
      and _fr.records[1]["run_s"] == 40 * 60
      and _fr.records[0]["p_target"] == 2.5 and abs(_fr.records[0]["plan_kwh"] - 2.0 * 59 / 60) < 0.05)
check("floor: COP from thermal / electric hours", fcm.FloorRuntime().cop_ratio({}) == fcm.DEFAULT_COP)
_fr2 = fcm.FloorRuntime()
_fr2.restore(_fr.as_store())
check("floor: the store round-trips", _fr2.as_store() == _fr.as_store())
check("floor: comfort power - more when the room lags, full at 1.2 degC too cold",
      fcm.comfort_power(2.0, 20.4, 20.5, 1.5, 5.0) == 2.0 and fcm.comfort_power(2.0, 19.3, 20.5, 1.5, 5.0) == 5.0
      and 2.0 < fcm.comfort_power(2.0, 19.9, 20.5, 1.5, 5.0) < 5.0 and fcm.comfort_power(0.5, None, 20.5, 1.5, 5.0) == 1.5)
_frc = fcm.FloorRuntime()
for m in range(0, 61):
    _frc.sample(_h0 + m * 60, {"pump": 80.0, "t_sup": 15.0, "t_ret": 18.0, "t_room": 24.0, "t_slab": None, "p_th": -2.5, "sp": 26.0}, 2.0, 1.0, cooling=True)
check("floor: while cooling nothing is learned (no running hours, no heat, no plan)",
      len(_frc.records) == 1 and _frc.records[0]["run_s"] == 0 and _frc.records[0]["th_kwh"] == 0
      and _frc.records[0]["plan_kwh"] == 0 and "p_target" not in _frc.records[0] and "cooling" in fcm.STAGES)
# 2026.10.38: heat demand off (hot water): the pump runs, but nothing is the floor's - the plan still counts
_frd = fcm.FloorRuntime()
for m in range(0, 61):
    _frd.sample(_h0 + m * 60, {"pump": 80.0, "t_sup": 50.0, "t_ret": 45.0, "t_room": 21.0, "t_slab": None, "p_th": 5.5,
                               "sp": 26.0, "demand": False}, None, 1.0)
check("floor: heat demand off (hot water) - no running hours, no heat into the floor, the plan counts",
      len(_frd.records) == 1 and _frd.records[0]["run_s"] == 0 and _frd.records[0]["th_kwh"] == 0
      and "t_sup" not in _frd.records[0] and abs(_frd.records[0]["plan_kwh"] - 1.0) < 0.05)
# 2026.11.13: the Qube's status and three-way valve - heat demand stays on while the Qube waits after
# reaching its return setpoint (standby, the pump runs, no heat) and while it makes hot water
_frq = fcm.FloorRuntime()
for m in range(-15, 121):
    if m < 0:
        st, vl, pth, ts, tr = "standby", "ch", 0.0, 27.0, 27.0
    elif m < 60:   # hour 1: start-up 5 min, heating 20, standby 15, start-up 5, heating 15
        ph = m % 40
        st = "compressor_startup" if ph < 5 else ("heating" if ph < 25 else "standby")
        vl, pth = "ch", (4.0 if st == "heating" else 0.0)
        ts, tr = (31.0, 27.0) if st == "heating" else (28.0, 27.5)
    else:          # hour 2: heating 30 min, then hot water 30 min
        st, vl = ("heating", "ch") if m < 90 else ("heating_dhw", "dhw")
        pth, ts, tr = (4.0, 31.0, 27.0) if m < 90 else (6.0, 50.0, 45.0)
    _frq.sample(_h0 + m * 60, {"pump": 60.0, "t_sup": ts, "t_ret": tr, "t_room": 20.5, "t_slab": None, "p_th": pth,
                               "sp": 28.0, "demand": True, "hp_state": st, "valve": vl}, None, 2.0)
_q1, _q2 = _frq.records[-2], _frq.records[-1]
check("floor + Qube: only the minutes it heats the floor count - not its start-up, the waits after the return setpoint, hot water",
      _q1["t_sup"] == 31.0 and _q1["t_ret"] == 27.0 and _q1["p_th"] == 4.0
      and 25 * 60 <= _q1["run_s"] <= 30 * 60 and abs(_q1["heat_s"] - 35 * 60) <= 60 and _q1.get("dhw_s", 0) == 0
      and abs(_q1["th_kwh"] - 4.0 * 35 / 60) < 0.1
      and _q2["t_sup"] == 31.0 and _q2["p_th"] == 4.0 and abs(_q2["dhw_s"] - 30 * 60) <= 60
      and abs(_q2["th_kwh"] - 4.0 * 30 / 60) < 0.1 and _q2["run_s"] <= 30 * 60)
_old_rows = [{"h": i, "run_s": 3000, "p_th": 4.0, "t_sup": 40.0, "t_ret": 36.0, "t_room": 20.0} for i in range(40)]
_new_rows = [{"h": 100 + i, "run_s": 3000, "p_th": 4.0, "t_sup": 31.0, "t_ret": 27.0, "t_room": 20.0, "heat_s": 3000} for i in range(10)]
check("floor + Qube: once hours have the status, the older hours (waits and hot water in them) no longer count",
      fcm.fit_emission(_old_rows)["n"] == 40 and fcm.fit_emission(_old_rows + _new_rows)["n"] == 10
      and abs(fcm.fit_emission(_old_rows + _new_rows)["u"] - 4.0 / 9.0) < 0.01)
# the heat demand switch, and switching the demand source clears what the old one gave
_rtd = heatpump_runtime.HeatPumpRuntime()
_rtd.merge([{"d": "2026-10-10", "e": 3.0, "t": 9.0}], _hp_today)
_rtd.set_demand({"2026-10-10": 0.2})
_rtd_store = _rtd.as_store()
_rtd2 = heatpump_runtime.HeatPumpRuntime()
_rtd2.restore({k: v for k, v in _rtd_store.items() if k != "demand_src"})
check("heat pump: the heat demand switch - on / off / can't tell",
      heatpump.switch_demand("on") is True and heatpump.switch_demand("off") is False
      and heatpump.switch_demand("unavailable") is None)
check("heat pump: a store from before counts as the thermostat; another source clears the demand hours once",
      _rtd2.demand_src == "climate" and not _rtd2.set_demand_source("climate")
      and _rtd2.set_demand_source("switch") and _rtd2.demand == {} and "dem" not in _rtd2.journal[0]
      and not _rtd2.set_demand_source("switch") and _rtd2.as_store()["demand_src"] == "switch")
# the house model's heat plan for floor control
_ph = heatpump_runtime.HeatPumpRuntime()
check("floor: no house model -> no heat plan", _ph.plan_heat(_h0, 20.0, [(5.0, 0.0, 0.0)] * 24, [20.5] * 24, 3.5) is None)

# -- summer-time change days: price units in real time (2026.10.25) -------------
_ams = ZoneInfo("Europe/Amsterdam")
_d1 = datetime(2026, 10, 25, 17, 45, tzinfo=_ams)          # the long day: 100 units
check("dst: the long day - 17:45 is unit 75 (the price list's 17:45), not 71",
      units.price_unit(_d1) == 75 and units.price_unit(datetime(2026, 10, 25, 1, 59, tzinfo=_ams)) == 7)
check("dst: the repeated hour counts twice (02:30 summer = unit 10, 02:30 winter = unit 14)",
      units.price_unit(datetime(2026, 10, 25, 2, 30, tzinfo=_ams)) == 10
      and units.price_unit(datetime(2026, 10, 25, 2, 30, fold=1, tzinfo=_ams)) == 14
      and units.price_unit(datetime(2026, 10, 25, 23, 45, tzinfo=_ams)) == 99)
check("dst: the short day - 17:45 is unit 67, the last quarter 91",
      units.price_unit(datetime(2026, 3, 29, 17, 45, tzinfo=_ams)) == 67
      and units.price_unit(datetime(2026, 3, 29, 23, 45, tzinfo=_ams)) == 91)
check("dst: a normal day stays hour * 4 + minute // 15",
      units.price_unit(datetime(2026, 10, 24, 23, 0, tzinfo=_ams)) == 92)
# the case from a live installation: planned the evening before, a block at
# units 147-156 / 167-169 / 192-196 (tomorrow = the long day)
_eve = datetime(2026, 10, 24, 23, 0, 30, tzinfo=_ams)
_s = display._unit_datetime(_eve, 92, 167)
check("dst: a block in tomorrow's unit 71 shows at 16:45 (winter time), not 17:45",
      _s.isoformat() == "2026-10-25T16:45:00+01:00"
      and display._unit_datetime(_eve, 92, 147).isoformat() == "2026-10-25T11:45:00+01:00"
      and display._unit_datetime(_eve, 92, 192).isoformat() == "2026-10-25T23:00:00+01:00"
      and display._format_time(_eve, 92, 167) == "Sun 16:45")
check("dst: and runs then - at 16:45 winter time the current unit is that block's unit",
      96 + units.price_unit(datetime(2026, 10, 25, 16, 45, tzinfo=_ams)) == 167)
_solar_pts = [{"period_start": f"2026-10-25T{h:02d}:00:00+0{2 if h < 3 else 1}:00", "pv_estimate": float(h)} for h in range(0, 24)]
_sf = forecasting.build_solar_forecast(_solar_pts, datetime(2026, 10, 25, 0, 10, tzinfo=_ams), 25)
check("dst: the solar forecast steps in real hours - hour 3 and 2 of the long day are both 02:00, 12:00 is index 13",
      _sf[2] == 2.0 and _sf[3] == 2.0 and _sf[13] == 12.0 and _sf[24] == 23.0)
_rates = forecasting.grid_charge_rates([0.0] * 30, datetime(2026, 10, 25, 23, 10, tzinfo=_ams), 4.0, None, 104, night_kw=2.0)
check("dst: charge rates start at the real hour and the night limit follows the clock (22:00 = unit 92 on the long day)",
      _rates[95] == 0.0 and _rates[96] == 0.5 and forecasting.unit_is_night(92, _d1) and not forecasting.unit_is_night(91, _d1)
      and forecasting.unit_is_night(88) and not forecasting.unit_is_night(87))
_lvl_now = datetime(2026, 10, 25, 16, 0, tzinfo=_ams)   # unit 68 on the long day
check("dst: the card's level at a unit counts real minutes",
      units.price_unit(_lvl_now) == 68
      and display._level_at_unit([10.0, 8.0, 6.0], 9.0, _lvl_now, 68) == 9.0
      and abs(display._level_at_unit([10.0, 8.0, 6.0], 9.0, _lvl_now, 72) - 10.0) < 1e-9
      and abs(display._level_at_unit([10.0, 8.0, 6.0], 9.0, _lvl_now, 76) - 8.0) < 1e-9)

# -- the speeds are grid setpoints, the max battery speeds the hard limit (2026.10.27) --
_flat = datetime(2026, 11, 3, 10, 0)
_r = forecasting.grid_charge_rates([-1.0] * 10, _flat, 10.0, 5.0, 48)
check("grid setpoint: 10 kW from the grid with the house on 1 kW and a 5 kW battery adds 6 kW to the forecast (5 in, 1 kW house no longer from it)",
      abs(_r[40] - 1.5) < 1e-9)
_r2 = forecasting.grid_charge_rates([-1.0] * 10, _flat, 4.0, 5.0, 48)
check("grid setpoint: 4 kW from the grid covers the house first - 3 kW into the battery (+4 against the forecast)",
      abs(_r2[40] - 1.0) < 1e-9)
check("grid setpoint: the battery's max per quarter", plans._max_per_unit(6.0) == 1.5 and plans._max_per_unit(None) == float("inf"))

_hp_args = dict(cur_unit=0, forecast_with_spike=high_breach_forecast, now=now_top_of_hour, discharge_speed_kw=10.0,
                high_threshold_kwh=33.0, low_threshold_kwh=3.0, usage=usage_flat, all_price=all_price,
                planning_horizon_hours=72, battery_now_kwh=10.0)
_hp_free = plans.compute_high_discharge_plan(None, **_hp_args)
_hp_cap = plans.compute_high_discharge_plan(None, max_discharge_kw=5.0, **_hp_args)
check("grid setpoint: a sale at 10 kW with a 5 kW battery is sized at 5 kW battery side - longer blocks",
      _hp_cap["active"] and abs(_hp_cap["effective_discharge_per_unit"] - 1.25) < 1e-9
      and _hp_free["effective_discharge_per_unit"] > 2.5
      and sum(b["end_unit"] - b["start_unit"] for b in _hp_cap["blocks"]) > sum(b["end_unit"] - b["start_unit"] for b in _hp_free["blocks"]))

# -- the night speeds are a limit (2026.10.27) --
check("night limit: a higher speed is lowered to the night speed, a lower one stays",
      forecasting.night_limit(10.0, 6.0) == 6.0 and forecasting.night_limit(3.0, 6.0) == 3.0 and forecasting.night_limit(4.0, None) == 4.0)
_nr = forecasting.grid_charge_rates([0.0] * 30, datetime(2026, 11, 3, 21, 0), 3.0, 10.0, 104, night_kw=6.0)
_nr2 = forecasting.grid_charge_rates([0.0] * 30, datetime(2026, 11, 3, 21, 0), 10.0, 20.0, 104, night_kw=6.0)
check("night limit: the charge rates - 3 kW stays 3 kW at night, 10 kW is 6 kW at night",
      _nr[84] == 0.75 and _nr[88] == 0.75 and _nr2[84] == 2.5 and _nr2[88] == 1.5)
_calls = []
def _fake(kw):
    _calls.append(kw)
    return {"active": True, "start_unit": 88, "end_unit": 92}
_pl = forecasting.night_discharge_plan(_fake, 3.0, 6.0)
check("night limit: a sale below the night speed isn't changed", _calls == [3.0] and "night_limited" not in _pl)
# the negative price plan's sale: what the max leaves after the house
_neg_args = dict(prev=None, cur_unit=0, now=datetime(2026, 11, 3, 0, 0), all_price=[0.1] * 16 + [-0.5] * 8 + [0.1] * 72,
                 threshold=-0.2, battery_forecast=[25.0] * 30, discharge_speed_kw=10.0, negative_price_charge_speed_kw=10.0,
                 low_threshold_kwh=3.0, high_threshold_kwh=30.0)
_n1 = plans.compute_negative_price_plan(**_neg_args, max_discharge_kw=5.0)
_n2 = plans.compute_negative_price_plan(**_neg_args, max_discharge_kw=5.0, usage=[2.0] * 30)
check("negative price plan: the sale is capped at the max minus the house (5 kW max, 2 kW house -> 3 kW)",
      abs(_n1["effective_discharge_per_unit"] - 1.25) < 1e-9 and abs(_n2["effective_discharge_per_unit"] - 0.75) < 1e-9
      and (_n2["discharge_end_unit"] - _n2["discharge_start_unit"]) > (_n1["discharge_end_unit"] - _n1["discharge_start_unit"]))

# -- the Victron EV charger (2026.10.27) -------------------------------------------
evc = _load("ev_charger")
evn = _load("ev_notify")
_ams2 = ZoneInfo("Europe/Amsterdam")
check("victron: typed answers - SOC, kWh, hour, car",
      evc.parse_soc("45 %") == 45.0 and evc.parse_soc("120") is None and evc.parse_kwh("12,5 kWh") == 12.5
      and evc.parse_hour("7") == (7, 0) and evc.parse_hour("07:30") == (7, 30) and evc.parse_hour("19u") == (19, 0)
      and evc.parse_hour("25") is None
      and evc.match_car("2", [{"name": "A"}, {"name": "Tiguan"}])["name"] == "Tiguan"
      and evc.match_car("tig", [{"name": "A"}, {"name": "Tiguan"}])["name"] == "Tiguan")
check("victron: what a car needs - 60 kWh, 40 -> 80 % = 24 kWh",
      evc.needed_kwh({"capacity_kwh": 60, "target_soc": 80, "efficiency": 100}, 40) == 24.0 and evc.needed_kwh({"capacity_kwh": None}, 40) is None)
# deadline plan: 11 kW, 10 kWh, no sun, quarters 8-11 cheapest
_t0 = int(datetime(2026, 11, 3, 18, 0, tzinfo=_ams2).timestamp())
_ps = int(datetime(2026, 11, 3, 0, 0, tzinfo=_ams2).timestamp())
_pr = [0.30] * 96 + [0.30] * 96
for _i in range(96 + 8, 96 + 12):
    _pr[_i] = 0.05
_dl = int(datetime(2026, 11, 4, 7, 0, tzinfo=_ams2).timestamp())
_pl = evc.plan_deadline(_t0, _dl, 10.0, [0.0] * 30, _t0, _pr, _ps, 4.14, 11.04)
check("victron: deadline plan - no sun, 10 kWh at 11 kW = the 4 cheapest quarters (02:00-03:00), full at about 02:54",
      _pl["windows"] == [[int(datetime(2026, 11, 4, 2, 0, tzinfo=_ams2).timestamp()), int(datetime(2026, 11, 4, 3, 0, tzinfo=_ams2).timestamp())]]
      and _pl["grid_kwh"] == 10.0 and _pl["solar_kwh"] == 0.0 and _pl["short_kwh"] == 0.0
      and datetime.fromtimestamp(_pl["end"], _ams2).strftime("%H:%M") == "02:54")
_net = [0.0] * 40
for _h in range(15, 20):      # tomorrow 09:00-14:00: 5 kWh/h surplus
    _net[_h] = 5.0
_pl2 = evc.plan_deadline(_t0, int(datetime(2026, 11, 4, 17, 0, tzinfo=_ams2).timestamp()), 20.0, _net, _t0, _pr, _ps, 4.14, 11.04)
check("victron: deadline plan - the sun first (5 h x 5 kW = 25 kWh available), nothing bought",
      _pl2["windows"] == [] and _pl2["solar_kwh"] == 20.0 and _pl2["grid_kwh"] == 0.0)
_pl3 = evc.plan_deadline(_t0, int(datetime(2026, 11, 4, 17, 0, tzinfo=_ams2).timestamp()), 30.0, _net, _t0, _pr, _ps, 4.14, 11.04)
check("victron: deadline plan - 5 kWh short of the sun is bought in the cheapest quarters (2 of them, no lone quarter)",
      len(_pl3["quarters"]) == 2 and _pl3["short_kwh"] == 0.0 and abs(_pl3["grid_kwh"] + _pl3["solar_kwh"] - 30.0) < 0.01
      and _pl3["windows"][0][1] - _pl3["windows"][0][0] == 1800)
_pl4 = evc.plan_deadline(_t0, _t0 + 3600, 30.0, [0.0] * 30, _t0, _pr, _ps, 4.14, 11.04)
check("victron: deadline plan - too little time: every quarter, the rest short",
      len(_pl4["quarters"]) == 4 and _pl4["short_kwh"] == 30.0 - 11.04 and _pl4["end"] is None)
check("victron: the charger - waiting = nothing (2026.10.31), unplugged = rest, asap = max, calm = min, deadline in a window = manual max, outside = Auto, done = stop",
      evc.charger_target({"choice": None, "since": 0}, 600, 6, 16) is None
      and evc.charger_target({"choice": None, "since": 0}, 60, 6, 16) is None
      and evc.REST_TARGET == {"mode": "manual", "charge": False, "current": None, "why": "unplugged"}
      and evc.charger_target({"choice": None, "since": 0, "external": True}, 600, 6, 16) is None
      and evc.charger_target({"choice": "asap"}, 0, 6, 16) == {"mode": "manual", "charge": True, "current": 16, "why": "asap"}
      and evc.charger_target({"choice": "calm"}, 0, 6, 16)["current"] == 6
      and evc.charger_target({"choice": "deadline", "need_kwh": 5, "windows": [[0, 900]]}, 100, 6, 16)["why"] == "grid_window"
      and evc.charger_target({"choice": "deadline", "need_kwh": 5, "windows": [[0, 900]]}, 1000, 6, 16)["mode"] == "auto"
      and evc.charger_target({"done": True, "choice": "asap"}, 0, 6, 16) is None
      and evc.charger_target(None, 0, 6, 16) is None)
check("victron: the grid window's energy per hour (11 kW, 02:00-03:00, 10 kWh left)",
      abs(sum(evc.grid_profile(_pl["windows"], _t0, 24, _t0, 11.04, 10.0)) - 10.0) < 1e-6
      and evc.grid_profile(_pl["windows"], _t0, 24, _t0, 11.04, 10.0)[8] == 10.0)
check("victron: the grid offset is added to the setpoint (idle 0 + 7.4 kW car; W, discharge positive flips it)",
      control.command_value("idle", 0.0, "W", "charge_positive", 0, offset_kw=7.4) == 7400.0
      and control.command_value("charge", 5.0, "W", "charge_positive", 0, offset_kw=7.4) == 12400.0
      and control.command_value("idle", 0.0, "W", "discharge_positive", -30, offset_kw=7.4) == -7430.0)
check("victron: action ids round-trip", evn.parse_action(evn.action_id("E1", "tok", "choice=asap")) == ("E1", "tok", "choice=asap")
      and evn.parse_action("OTHER:x") is None)

# the conversation
_vrt = ev_runtime.EvRuntime()
_vcar = {"id": "c1", "name": "Tiguan", "capacity_kwh": 60.0, "target_soc": 80, "efficiency": 100}
_vconf = {"phases": 3, "min_current": 6, "max_current": 16, "predict": False, "cars": [_vcar]}
def _vin(connected, status="connected", notify=True):
    return {"connected": connected, "status": status, "entry_id": "E1", "language": "nl", "notify": notify,
            "notify_services": ["mobile_app_x"], "prices": _pr, "price_start": _ps}
_vn = datetime(2026, 11, 3, 17, 30, tzinfo=_ams2)
_vrt.morning_day = "2026-11-03"   # (the morning question is tested below)
_manual = _vrt.save(None, {"start": int(datetime(2026, 11, 3, 18, 0, tzinfo=_ams2).timestamp()), "kwh": 15.0, "mode": "fixed", "enabled": False}, int(_vn.timestamp()))
_vrt.update(_vconf, _vn, _ams2, 6, [0.0] * 121, 0.0, 500.0, victron=_vin(False))
check("victron: nothing plugged in - no conversation", _vrt.flow is None and _vrt.outbox == [])
_t, _va = _vrt.update(_vconf, _vn, _ams2, 6, [0.0] * 121, 0.0, 500.0, victron=_vin(True))
_msg = _vrt.outbox[0]["payload"] if _vrt.outbox else {}
check("victron: plugged in - a session (the planned 18:00 one it overlaps is gone, its 15 kWh the estimate) and the question with three buttons",
      _vrt.flow is not None and _manual not in [s["id"] for s in _va["sessions"]]
      and _va["sessions"][0]["kwh"] == 15.0 and _va["sessions"][0]["running"]
      and "Tiguan is aangesloten" in _msg.get("message", "") and len(_msg["data"]["actions"]) == 3
      and _msg["data"]["actions"][2]["title"] == "Vol voor tijd X")
_tok = _vrt.flow["token"]
check("victron: an old notification's tap does nothing", _vrt.answer("old", "choice=asap", None, int(_vn.timestamp())) is False)
_vrt.outbox = []
_vrt.answer(_tok, "choice=deadline", None, int(_vn.timestamp()))
check("victron: 'full by a time' -> today / tomorrow / the day after (by their day of the week) / doesn't matter (2026.10.31)",
      [a["title"] for a in _vrt.outbox[-1]["payload"]["data"]["actions"]] == ["Vandaag", "Woensdag", "Donderdag", "Maakt niet uit"])
_vrt.answer(_tok, "day=tomorrow", None, int(_vn.timestamp()))
check("victron: then the hour, typed", _vrt.outbox[-1]["payload"]["data"]["actions"][0]["behavior"] == "textInput")
_vrt.answer(_tok, "hour", "half acht", int(_vn.timestamp()))
check("victron: a reply that isn't a time asks again", _vrt.flow["deadline"] is None and _vrt.flow["step"] == "hour")
_vrt.answer(_tok, "hour", "7", int(_vn.timestamp()))
check("victron: 7 -> tomorrow 07:00, then the SOC",
      _vrt.flow["deadline"] == _dl and _vrt.flow["step"] == "soc")
_vrt.answer(_tok, "soc", "40", int(_vn.timestamp()))
_vrt.outbox = []
_t2, _va2 = _vrt.update(_vconf, _vn, _ams2, 6, [0.0] * 121, 0.0, 500.0, victron=_vin(True))
_ch = _va2["charger"]["session"]
check("victron: SOC 40 % -> 24 kWh, planned in the cheapest quarters before 07:00 (02:00-03:00 first) and announced",
      _vrt.flow["need_kwh"] == 24.0 and _ch["grid_kwh"] == 24.0 and _ch["short_kwh"] == 0.0 and _ch["question"] is None
      and any(w[0].startswith("2026-11-04T02:00") for w in _ch["windows"])
      and "Vol om wo 07:00" in _vrt.outbox[0]["payload"]["message"] and _va2["sessions"][0]["kwh"] == 24.0)
check("victron: the grid window's energy is reported apart (the house battery stays out of it)",
      _va2["grid_120h"] == _t2 and sum(_t2[1:]) > 0)
_win = _vrt.flow["windows"][0]
_outside = next(t for t in range(int(_vn.timestamp()), _dl, 900) if not evc.in_windows(t, _vrt.flow["windows"]))
check("victron: in a window the charger runs manual at the plan's own current, outside on Auto",
      evc.charger_target(_vrt.flow, _win[0] + 60, 6, 16) == {"mode": "manual", "charge": True, "current": _vrt.flow["plan"]["current_a"], "why": "grid_window"}
      and evc.charger_target(_vrt.flow, _outside, 6, 16)["mode"] == "auto")
# 24 kWh in: done
_vrt.update(_vconf, datetime(2026, 11, 4, 4, 0, tzinfo=_ams2), _ams2, 6, [0.0] * 121, 0.0, 524.0, victron=_vin(True))
check("victron: the energy in -> done by the sums: the charger is left as it is (the car stops itself)", _vrt.flow["done"] is True
      and evc.charger_target(_vrt.flow, 0, 6, 16) is None)
_vrt.update(_vconf, datetime(2026, 11, 4, 7, 30, tzinfo=_ams2), _ams2, 6, [0.0] * 121, 0.0, 524.0, victron=_vin(False, "disconnected"))
check("victron: unplugged - the session is finished and its notification cleared",
      _vrt.flow is None and _vrt.outbox[-1]["payload"]["message"] == "clear_notification")
# asap with two cars
_vrt2 = ev_runtime.EvRuntime()
_vrt2.morning_day = "2026-11-03"
_vconf2 = {**_vconf, "cars": [_vcar, {"id": "c2", "name": "Zoe", "capacity_kwh": None, "target_soc": 80}]}
_vrt2.update(_vconf2, _vn, _ams2, 6, [0.0] * 121, 0.0, 10.0, victron=_vin(True))
check("victron: two cars -> first which one", [a["title"] for a in _vrt2.outbox[0]["payload"]["data"]["actions"]] == ["Tiguan", "Zoe"])
_tk2 = _vrt2.flow["token"]
_vrt2.answer(_tk2, "car=c2", None, int(_vn.timestamp()))
_vrt2.answer(_tk2, "choice=asap", None, int(_vn.timestamp()))
check("victron: a car without a battery size is asked for kWh", _vrt2.flow["step"] == "kwh")
_vrt2.answer(_tk2, "kwh", "11", int(_vn.timestamp()))
_vrt2.outbox = []
_vrt2.update(_vconf2, _vn, _ams2, 6, [0.0] * 121, 0.0, 10.0, victron=_vin(True))
check("victron: as fast as possible - 11 kWh at 11.04 kW, full at about 18:30",
      "vol rond 18:29" in _vrt2.outbox[0]["payload"]["message"]
      and evc.charger_target(_vrt2.flow, 0, 6, 16)["current"] == 16)
# the morning question
_vrt3 = ev_runtime.EvRuntime()
_m9 = datetime(2026, 11, 3, 9, 5, tzinfo=_ams2)
_ms = _vrt3.save(None, {"start": int(datetime(2026, 11, 3, 18, 0, tzinfo=_ams2).timestamp()), "kwh": 15.0, "mode": "fixed"}, int(_m9.timestamp()))
_vrt3.update(_vconf, datetime(2026, 11, 3, 8, 55, tzinfo=_ams2), _ams2, 6, [0.0] * 121, 0.0, 0.0, victron=_vin(False))
check("victron: no morning question before 09:00", _vrt3.outbox == [])
_vrt3.update(_vconf, _m9, _ams2, 6, [0.0] * 121, 0.0, 0.0, victron=_vin(False))
_mq = _vrt3.outbox[0]["payload"]
check("victron: 09:00 - the session at 18:00 today: still right?",
      "vandaag om 18:00" in _mq["message"] and [a["title"] for a in _mq["data"]["actions"]] == ["Ja", "Nee"])
_vrt3.outbox = []
_vrt3.update(_vconf, _m9 + timedelta(minutes=5), _ams2, 6, [0.0] * 121, 0.0, 0.0, victron=_vin(False))
check("victron: asked once a day", _vrt3.outbox == [])
_mtok = _vrt3.morning[_ms]["token"]
_vrt3.answer(_mtok, f"m_yes={_ms}", None, int(_m9.timestamp()))
check("victron: yes -> the expected SOC", _vrt3.outbox[-1]["payload"]["data"]["actions"][0]["behavior"] == "textInput")
_vrt3.answer(_mtok, f"m_val={_ms}", "55", int(_m9.timestamp()))
_t3, _va3 = _vrt3.update(_vconf, _m9, _ams2, 6, [0.0] * 121, 0.0, 0.0, victron=_vin(False))
check("victron: SOC 55 % -> the session becomes 15 kWh (55 -> 80 % of 60 kWh)", _va3["sessions"][0]["kwh"] == 15.0
      and _va3["sessions"][0]["start_soc"] == 55)
_vrt4 = ev_runtime.EvRuntime()
_ms4 = _vrt4.save(None, {"start": int(datetime(2026, 11, 3, 18, 0, tzinfo=_ams2).timestamp()), "kwh": 15.0, "mode": "fixed"}, int(_m9.timestamp()))
_vrt4.update(_vconf, _m9, _ams2, 6, [0.0] * 121, 0.0, 0.0, victron=_vin(False))
_vrt4.answer(_vrt4.morning[_ms4]["token"], f"m_no={_ms4}", None, int(_m9.timestamp()))
_t4, _va4 = _vrt4.update(_vconf, _m9, _ams2, 6, [0.0] * 121, 0.0, 0.0, victron=_vin(False))
check("victron: no -> the session is switched off, it stays on the card (2026.10.37)",
      [(x["id"], x["enabled"]) for x in _va4["sessions"]] == [(_ms4, False)])
check("victron: the store round-trips the conversation",
      ev_runtime.EvRuntime().as_store() != _vrt2.as_store() and _vrt2.as_store()["flow"]["choice"] == "asap")

# the same plan from the EV card (service ev_charge_plan)
_vrt5 = ev_runtime.EvRuntime()
_vrt5.morning_day = "2026-11-03"
_vrt5.update(_vconf2, _vn, _ams2, 6, [0.0] * 121, 0.0, 10.0, victron=_vin(False))
_err = None
try:
    _vrt5.set_plan({"choice": "asap"}, int(_vn.timestamp()))
except ValueError as e:
    _err = str(e)
check("card plan: nothing plugged in -> an error", _err == "No car is plugged in")
_vrt5.update(_vconf2, _vn, _ams2, 6, [0.0] * 121, 0.0, 10.0, victron=_vin(True))
_old_token = _vrt5.flow["token"]
def _plan_err(fields):
    try:
        _vrt5.set_plan(fields, int(_vn.timestamp()))
    except ValueError as e:
        return str(e)
    return None
check("card plan: what's missing is said - the car (two cars), the time, the SOC, a passed time",
      _plan_err({"choice": "asap"}) == "Pick the car"
      and _plan_err({"car": "c1", "choice": "deadline", "day": "today"}) == "Give the time it should be full"
      and _plan_err({"car": "c1", "choice": "deadline", "day": "today", "hour": "07:00", "soc": 40}) == "That time has passed"
      and _plan_err({"car": "c1", "choice": "deadline", "day": "tomorrow", "hour": "07:00"}) == "Give the car's state of charge"
      and _plan_err({"car": "c2", "choice": "calm", "soc": 40}) == "This car has no battery size: give the kWh"
      and _vrt5.flow["choice"] is None)
_vrt5.outbox = []
_vrt5.set_plan({"car": "c1", "choice": "deadline", "day": "tomorrow", "hour": "07:00", "soc": 40}, int(_vn.timestamp()))
check("card plan: tomorrow 07:00 at 40 % - set in one go, the phone's question withdrawn (cleared, old buttons dead)",
      _vrt5.flow["car"] == "c1" and _vrt5.flow["deadline"] == _dl and _vrt5.flow["need_kwh"] == 24.0
      and _vrt5.outbox[-1]["payload"]["message"] == "clear_notification" and _vrt5.flow["token"] != _old_token
      and _vrt5.answer(_old_token, "choice=asap", None, int(_vn.timestamp())) is False)
_vrt5.outbox = []
_t5, _va5 = _vrt5.update(_vconf2, _vn, _ams2, 6, [0.0] * 121, 0.0, 10.0, victron=_vin(True))
check("card plan: the end time comes as a notification, the plan is on the attribute",
      "Vol om wo 07:00" in _vrt5.outbox[0]["payload"]["message"] and _va5["charger"]["session"]["grid_kwh"] == 24.0)
_vrt5.set_plan({"choice": "asap"}, int(_vn.timestamp()))
check("card plan: changing it later keeps the known car and SOC (24 kWh, now as fast as possible)",
      _vrt5.flow["choice"] == "asap" and _vrt5.flow["need_kwh"] == 24.0 and _vrt5.flow["deadline"] is None
      and evc.charger_target(_vrt5.flow, 0, 6, 16)["current"] == 16)

# the plugged-in car's session can't get lost (2026.10.28)
_vrt6 = ev_runtime.EvRuntime()
_vrt6.morning_day = "2026-11-03"
_vrt6.update(_vconf, _vn, _ams2, 6, [0.0] * 121, 0.0, 10.0, victron=_vin(True))
_sid6 = _vrt6.flow["sid"]
_err6 = None
try:
    _vrt6.remove(_sid6)
except ValueError as e:
    _err6 = str(e)
check("victron: the plugged-in car's session can't be removed on the card", _err6 is not None and "plugged-in" in _err6)
_vrt6.manual = []            # lost anyway (e.g. removed by an older version)
_vrt6.running = None
_t6, _va6 = _vrt6.update(_vconf, _vn + timedelta(hours=2), _ams2, 6, [0.0] * 121, 0.0, 11.0, victron=_vin(True))
check("victron: ... and comes back by itself, running, delivered counted from plugging in",
      [s["id"] for s in _va6["sessions"]] == [_sid6] and _va6["sessions"][0]["running"]
      and _va6["sessions"][0]["delivered_kwh"] == 1.0)

# started by the charger itself (2026.10.28): "now, at its current" - left alone
check("victron: charging by itself = charging and not on Auto",
      evc.charging_by_itself(3500.0, "charging", "manual") and evc.charging_by_itself(3500.0, "charging", "auto")
      and not evc.charging_by_itself(0.0, "connected", "manual") and evc.charging_by_itself(None, "start_charging", "scheduled_charge"))
_vrt7 = ev_runtime.EvRuntime()
_vrt7.morning_day = "2026-11-03"
def _vin7(connected, status, power, mode, current=10.0):
    return {**_vin(connected, status), "power_w": power, "mode": mode, "set_current": current}
_t7, _va7 = _vrt7.update(_vconf, _vn, _ams2, 6, [0.0] * 121, 2300.0, 10.0, victron=_vin7(True, "charging", 2300.0, "manual"))
check("victron: plugged in and charging by itself -> left alone, forecast at its current (10 A), still asked",
      _vrt7.flow["external"] and evc.charger_target(_vrt7.flow, int(_vn.timestamp()) + 600, 6, 16) is None
      and _va7["sessions"][0]["mode"] == "fixed" and _va7["sessions"][0]["current_a"] == 10
      and _va7["charger"]["session"]["external"] and "aangesloten" in _vrt7.outbox[0]["payload"]["message"])
_vrt7.set_plan({"choice": "calm", "soc": 70}, int(_vn.timestamp()))
check("victron: a choice afterwards takes over again", not _vrt7.flow["external"]
      and evc.charger_target(_vrt7.flow, int(_vn.timestamp()), 6, 16)["current"] == 6)
_vrt8 = ev_runtime.EvRuntime()
_vrt8.morning_day = "2026-11-03"
_vrt8.update(_vconf, _vn, _ams2, 6, [0.0] * 121, 0.0, 10.0, victron=_vin7(True, "connected", 0.0, "manual"))
_vrt8.update(_vconf, _vn + timedelta(minutes=1), _ams2, 6, [0.0] * 121, 3000.0, 10.0, victron=_vin7(True, "charging", 3000.0, "manual"))
check("victron: ... also when it starts a minute after plugging in (its auto start)", _vrt8.flow["external"])

# full by: its own speed, an hour early, tight (2026.10.29)
_fb = evc.plan_full_by(_t0, _dl, 10.0, [0.0] * 30, _t0, _pr, _ps, 3, 6, 16)
check("full by: 10 kWh by 07:00 from 18:00 -> done by 06:00 - 15 A fits it in the 4 cheapest quarters; a calmer one needs dear quarters, more than 2 ct/kWh extra (2026.11.7)",
      _fb["current_a"] == 15 and not _fb["tight"] and _fb["short_kwh"] == 0.0
      and _fb["ready_by"] == _dl - 3600 and _fb["end"] <= _dl - 3600 and abs(_fb["grid_kw"] - evc.power_kw(15, 3)) < 1e-9)
_fb_flat = evc.plan_full_by(_t0, _dl, 4.0, [0.0] * 30, _t0, [0.25] * len(_pr), _ps, 3, 6, 16)
check("full by: flat prices - every current costs the same, the lowest (6 A): calm", _fb_flat["current_a"] == 6)
_fb2 = evc.plan_full_by(_t0, _t0 + 4 * 3600, 30.0, [0.0] * 30, _t0, _pr, _ps, 3, 6, 16)
check("full by: 30 kWh in 4 hours (done in 3) -> a higher current: 15 A (10.35 kW x 3 h)",
      not _fb2["tight"] and _fb2["current_a"] >= 15 and _fb2["short_kwh"] == 0.0)
_fb3 = evc.plan_full_by(_t0, _t0 + 2 * 3600, 30.0, [0.0] * 30, _t0, _pr, _ps, 3, 6, 16)
check("full by: 30 kWh in 2 hours -> tight: right away at the max, what's in by then, the end after the deadline",
      _fb3["tight"] and _fb3["current_a"] == 16 and abs(_fb3["reach_kwh"] - 22.08) < 0.01
      and _fb3["end"] > _t0 + 2 * 3600 and evc.in_windows(_t0 + 60, _fb3["windows"]))
check("victron: solar choice -> the charger on Auto; a current set on the card counts for asap/calm",
      evc.charger_target({"choice": "solar"}, 0, 6, 16)["mode"] == "auto"
      and evc.charger_target({"choice": "asap", "current_a": 10}, 0, 6, 16)["current"] == 10)
_vrt9 = ev_runtime.EvRuntime()
_vrt9.morning_day = "2026-11-03"
_vrt9.update(_vconf, _vn, _ams2, 6, [0.0] * 121, 0.0, 10.0, victron=_vin(True))
_vrt9.set_plan({"choice": "asap", "soc": 40, "target_soc": 90, "current_a": 10}, int(_vn.timestamp()))
_t9, _va9 = _vrt9.update(_vconf, _vn, _ams2, 6, [0.0] * 121, 0.0, 10.0, victron=_vin(True))
_cs9 = _va9["charger"]["session"]
check("card plan: the card's current (10 A) and target (90 %) - 30 kWh, the session at 10 A, the attribute for the card",
      _vrt9.flow["need_kwh"] == 30.0 and _cs9["current_a"] == 10 and _cs9["target_soc"] == 90.0
      and _va9["sessions"][0]["current_a"] == 10 and _cs9["soc_now"] == 40.0
      and evc.charger_target(_vrt9.flow, 0, 6, 16)["current"] == 10)
_vrt9.set_plan({"choice": "solar"}, int(_vn.timestamp()))
check("card plan: solar needs no new SOC; the current override goes", _vrt9.flow["choice"] == "solar" and _vrt9.flow["current_a"] is None
      and evc.charger_target(_vrt9.flow, 0, 6, 16)["mode"] == "auto")

# step 2 (2026.10.29): a planned session's plan is taken over at plug-in; the plug-in log; predictions per connection
_vrtA = ev_runtime.EvRuntime()
_vrtA.morning_day = "2026-11-03"
_dlA = int(datetime(2026, 11, 4, 7, 0, tzinfo=_ams2).timestamp())
_mA = _vrtA.save(None, {"start": int(datetime(2026, 11, 3, 18, 0, tzinfo=_ams2).timestamp()), "kwh": 12.0, "mode": "deadline", "deadline": _dlA}, int(_vn.timestamp()))
_tA, _vaA = _vrtA.update(_vconf, _vn, _ams2, 6, [0.0] * 121, 0.0, 100.0, victron=_vin(False))
_planned = [s for s in _vaA["sessions"] if s["id"] == _mA][0]
check("planned full by: forecast with its own plan (calm current, done an hour early), the grid part apart",
      _planned["full_by"] is not None and _planned["full_by"]["current_a"] >= 6 and not _planned["full_by"]["tight"]
      and _planned["deadline"].startswith("2026-11-04T07:00") and abs(sum(_vaA["grid_120h"]) - sum(_tA)) < 0.01 and sum(_tA) > 11.9)
# 2026.11.24: switched off, a planned "full by" counts for nothing - also not its grid part (that
# came off the house's usage, the house at 0 or below in those hours)
import copy as _copyB  # noqa: E402
_vrtB = _copyB.deepcopy(_vrtA)
_vrtB.save(_mA, {"enabled": False}, int(_vn.timestamp()))
_tB, _vaB = _vrtB.update(_vconf, _vn, _ams2, 6, [0.0] * 121, 0.0, 100.0, victron=_vin(False))
check("planned full by switched off: nothing in the forecast, no grid part either",
      sum(_tB) == 0.0 and sum(_vaB["grid_120h"]) == 0.0
      and [s for s in _vaB["sessions"] if s["id"] == _mA][0]["enabled"] is False)
_vrtA.outbox = []
_tA2, _vaA2 = _vrtA.update(_vconf, _vn, _ams2, 6, [0.0] * 121, 0.0, 100.0, victron=_vin(True))
_qA = _vrtA.outbox[0]["payload"]
check("plug-in during it: its plan taken over right away (full by 07:00, 12 kWh), the phone only asks whether it's right",
      _vrtA.flow["choice"] == "deadline" and _vrtA.flow["deadline"] == _dlA and _vrtA.flow["need_kwh"] == 12.0
      and "overgenomen" in _qA["message"] and "vol om" in _qA["message"] and "Staat hij op" in _qA["message"] and "naar 80 %" in _qA["message"] and "kWh" not in _qA["message"]
      and [a["title"] for a in _qA["data"]["actions"]] == ["Laadstand", "Ja", "Anders"]
      and _qA["data"]["actions"][0].get("behavior") == "textInput" and _vaA2["charger"]["session"]["grid_kwh"] == 12.0)
_tkA = _vrtA.flow["token"]
# 2026.11.21: the state of charge typed in that notification replaces the planned kWh, the plan stays
import copy as _copy  # noqa: E402
_vrtS = _copy.deepcopy(_vrtA)
_vrtS.outbox = []
_tgtS = _vrtS.flow["target_soc"] if _vrtS.flow.get("target_soc") is not None else _vcar["target_soc"]
_vrtS.answer(_tkA, "asoc", "40", int(_vn.timestamp()))
check("taken over: the state of charge answered (40 %) -> what's needed from it, the plan stays (full by 07:00)",
      _vrtS.flow["step"] is None and _vrtS.flow["soc"] == 40.0 and _vrtS.flow["choice"] == "deadline" and _vrtS.flow["deadline"] == _dlA
      and _vrtS.flow["need_kwh"] == evc.needed_kwh(_vcar, 40, _tgtS) and _vrtS.flow["announce"])
check("taken over: no number -> asked again", not _copy.deepcopy(_vrtA).answer(_tkA, "asoc", "geen idee", int(_vn.timestamp())))
_vrtA.outbox = []
_vrtA.answer(_tkA, "ok=1", None, int(_vn.timestamp()))
_vrtA.update(_vconf, _vn, _ams2, 6, [0.0] * 121, 0.0, 100.0, victron=_vin(True))
check("'yes' -> the plan stays, the end time comes", _vrtA.flow["step"] is None and "Vol om" in _vrtA.outbox[0]["payload"]["message"])
_vrtA.answer(_tkA, "change=1", None, int(_vn.timestamp()))
check("'something else' -> the usual question (the plan stays until a choice)", _vrtA.flow["step"] == "choice" and _vrtA.flow["choice"] == "deadline")
# it really charges (2026.10.37: only then is it a session) ...
_vrtA.update(_vconf, _vn + timedelta(minutes=30), _ams2, 6, [0.0] * 121, 0.0, 101.0, victron={**_vin(True, "charging"), "power_w": 7000.0})
# unplugged: the connection goes in the log
_vrtA.update(_vconf, datetime(2026, 11, 4, 7, 20, tzinfo=_ams2), _ams2, 6, [0.0] * 121, 0.0, 112.0, victron=_vin(False, "disconnected"))
check("the plug-in log: on / off / kWh / choice / deadline / car",
      len(_vrtA.log) == 1 and _vrtA.log[0]["kwh"] == 12.0 and _vrtA.log[0]["choice"] == "deadline"
      and _vrtA.log[0]["deadline"] == _dlA and _vrtA.log[0]["car"] == "c1"
      and _vrtA.log[0]["off"] - _vrtA.log[0]["on"] == int((datetime(2026, 11, 4, 7, 20, tzinfo=_ams2) - _vn).total_seconds())
      and ev_runtime.EvRuntime().as_store().get("log") == [])
# predictions per connection: 6 Tuesdays plugged in 18:xx-07:30, two charge blocks each, no choice
_logB = []
for _w in range(1, 7):
    _on = datetime(2026, 11, 3, 18, 10, tzinfo=_ams2) - timedelta(weeks=_w)
    _logB.append({"car": "c1", "on": int(_on.timestamp()), "off": int((_on + timedelta(hours=13, minutes=20)).timestamp()), "kwh": 9.0, "choice": None, "deadline": None})
_conn = ev.detect_connections(_logB, [datetime(2026, 11, 3, tzinfo=_ams2)], 6, 3, 6, 16, _ams2)
check("from the log: one session per connection - a long stay becomes 'full by' the usual unplug time (07:30)",
      len(_conn) == 1 and _conn[0]["mode"] == "deadline" and _conn[0]["kwh"] == 9.0 and _conn[0]["source"] == "log"
      and datetime.fromtimestamp(_conn[0]["deadline"], _ams2).strftime("%d %H:%M") == "04 07:30"
      and datetime.fromtimestamp(_conn[0]["start"], _ams2).hour == 18)
_logC = [dict(c, choice="calm", off=c["on"] + 3 * 3600) for c in _logB]
_conn2 = ev.detect_connections(_logC, [datetime(2026, 11, 3, tzinfo=_ams2)], 6, 3, 6, 16, _ams2)
check("from the log: the way chosen most often (slow)", _conn2[0]["mode"] == "fixed" and _conn2[0]["current_a"] == 6)
_vrtL = ev_runtime.EvRuntime()
_vrtL.morning_day = "2026-11-03"
_vrtL.log = _logB
_vrtL.log_since = int(_vn.timestamp()) - 7 * 7 * 86400
_tL, _vaL = _vrtL.update({**_vconf, "predict": True}, _vn, _ams2, 6, [0.0] * 121, 0.0, 0.0, victron=_vin(False))
check("with six weeks of log the predictions come from it", any(s["id"].startswith("h:2026-11-03T18") and s["source"] == "log" for s in _vaL["sessions"]))
_vrtL2 = ev_runtime.EvRuntime()
_vrtL2.log = _logB
_vrtL2.update({**_vconf, "predict": True}, _vn, _ams2, 6, [0.0] * 121, 0.0, 0.0, victron=_vin(False))
check("... and not before (log started just now)", _vrtL2.log_since == int(_vn.timestamp()))

# 2026.10.31: plugged in without an answer - a session predicted from the
# charging energy is taken over too; nothing planned -> nothing is started;
# unplugged -> the charger back to rest
_vrtE = ev_runtime.EvRuntime()
_vrtE.morning_day = "2026-11-03"
_vrtE.update(_vconf, _vn, _ams2, 6, [0.0] * 121, 0.0, 500.0, victron=_vin(False))
_hE = int(_vn.replace(minute=0).timestamp())
_predE = {"id": "h:energy", "start": _hE + 3600, "kwh": 12.0, "mode": "fixed", "current_a": 10, "label": ev.LABEL_HISTORY, "enabled": True, "car": None}
_vrtE._victron_track([_predE], True, "connected", 500.0, int(_vn.timestamp()), 10.0)
check("no answer: a predicted session (fixed, 10 A, 12 kWh) is taken over",
      _vrtE.flow["adopted"] == "h:energy" and _vrtE.flow["choice"] == "asap" and _vrtE.flow["current_a"] == 10
      and _vrtE.flow["step"] == "confirm"
      and evc.charger_target(_vrtE.flow, int(_vn.timestamp()), 6, 16) == {"mode": "manual", "charge": True, "current": 10, "why": "asap"})
_vrtF = ev_runtime.EvRuntime()
_vrtF.morning_day = "2026-11-03"
_vrtF.update(_vconf, _vn, _ams2, 6, [0.0] * 121, 0.0, 500.0, victron=_vin(False))
_vrtF._victron_track([dict(_predE, start=_hE + 6 * 3600)], True, "connected", 500.0, int(_vn.timestamp()), 10.0)
check("no answer, nothing planned or predicted in reach: nothing is started",
      _vrtF.flow["choice"] is None and _vrtF.flow.get("adopted") is None
      and evc.charger_target(_vrtF.flow, int(_vn.timestamp()) + 3600, 6, 16) is None and not _vrtF.rest_charger)
_vrtF._victron_track([], False, "disconnected", 503.0, int(_vn.timestamp()) + 3600, 10.0)
check("unplugged: the charger goes back to rest (manual, off), stored",
      _vrtF.flow is None and _vrtF.rest_charger and _vrtF.as_store()["rest_charger"] is True)

# 2026.10.31: the day after tomorrow, named by its day of the week
_vrtD = ev_runtime.EvRuntime()
_vrtD.morning_day = "2026-11-03"
_vrtD.update(_vconf, _vn, _ams2, 6, [0.0] * 121, 0.0, 500.0, victron=_vin(True))
_tokD = _vrtD.flow["token"]
_vrtD.answer(_tokD, "choice=deadline", None, int(_vn.timestamp()))
_vrtD.answer(_tokD, "day=after", None, int(_vn.timestamp()))
_hourQ = _vrtD.outbox[-1]["payload"]["message"]
_vrtD.answer(_tokD, "hour", "8", int(_vn.timestamp()))
check("victron: the day after -> 'hoe laat ... (donderdag)', 8 -> Thu 08:00",
      "(donderdag)" in _hourQ
      and _vrtD.flow["deadline"] == int(datetime(2026, 11, 5, 8, 0, tzinfo=_ams2).timestamp()))
check("weekday names: today / tomorrow on a button and in a sentence",
      evn.day_name("nl", 0, int(_vn.timestamp()), _ams2) == "vandaag" and evn.day_name("nl", 1, int(_vn.timestamp()), _ams2, True) == "Woensdag"
      and evn.day_name("en", 2, int(_vn.timestamp()), _ams2) == "Thursday")

# 2026.10.32: trimming what's no longer needed keeps the cheapest result - up
# to then whole blocks went first, so a cheap short block could be dropped
# while expensive quarters added to lengthen another block stayed
_tr_price = [0.05, 0.22, 0.22, 0.15, 0.3, 0.08, 0.05, 0.22]
_tr = plans._schedule_charge([(8, 4.0, True)], [1.0] * 8, _tr_price, _tr_price, 0, 8, 1.0, 1.0, 2, [], 0, 100.0)
check("charge blocks: the cheap blocks are kept, not the expensive lengthening (0.05+0.22 and 0.08+0.05, not 0.05+0.22+0.22+0.15)",
      _tr == [0, 1, 5, 6])
# 2026.10.40: a soft part only in quarters at most the average known price (0.161 here), and a block of
# only soft parts that would have to be lengthened into dearer quarters is left out
_tr_soft = plans._schedule_charge([(8, 4.0, False)], [1.0] * 8, _tr_price, _tr_price, 0, 8, 1.0, 1.0, 2, [], 0, 100.0)
check("charge blocks: soft parts never stretched into the dearer quarters (only 0.08+0.05 kept)", _tr_soft == [5, 6])
# needed after the known prices (deadline 12 > 8): bought now as a soft part, in the cheap quarters only
_tr_after = plans._schedule_charge([(12, 3.0, True)], [1.0] * 8, _tr_price, _tr_price, 0, 8, 1.0, 1.0, 1, [], 0, 100.0)
check("charge blocks: needed after the known prices -> bought now, only at most the average price",
      _tr_after == [0, 5, 6])
_tr_full = plans._schedule_charge([(12, 3.0, True)], [1.0] * 8, _tr_price, _tr_price, 0, 8, 1.0, 1.0, 1,
                                  [28.0] * 4, 0, 30.0)
check("charge blocks: ... and only where it fits under 100 % (2 kWh room: the two 0.05 quarters)",
      _tr_full == [0, 6])

# 2026.10.33: a full charge that's only scheduled no longer holds the other
# plans back; the low charge plan counts its quarters
_fs_full = {"active": True, "phase": "scheduled", "start_unit": 140, "end_unit": 142, "effective_charge_per_unit": 0.4,
            "blocks": [{"start_unit": 140, "end_unit": 142, "kwh": 0.8, "target_level_kwh": 5.0, "rates": [0.4, 0.4]},
                       {"start_unit": 150, "end_unit": 152, "kwh": 0.8, "target_level_kwh": 6.0, "rates": [0.4, 0.4]}]}
_fs_low = {"active": True, "start_unit": 106, "end_unit": 116, "breach_unit": 172}
_fs_args = (0.0, 0.0, 106, _fs_full, {"active": False}, {"active": False})
check("full charge scheduled: a low charge window that's now goes ahead (2026.10.33)",
      plans.compute_system_status_and_action(*_fs_args, _fs_low, {"active": False, "breach_unit": 999999}, 6.0, 4.5, 1.7, 2.8, [0.1] * 192)
      == ("Start charge", "charge"))
check("full charge scheduled: with nothing else going on still 'Full charge scheduled'",
      plans.compute_system_status_and_action(*_fs_args, {"active": False, "breach_unit": 999999}, {"active": False, "breach_unit": 999999},
                                             6.0, 4.5, 1.7, 2.8, [0.1] * 192) == ("Full charge scheduled", "idle")
      and plans.compute_system_status_and_action(0.0, 0.0, 120, _fs_full, {"active": False}, {"active": False}, _fs_low,
                                                 {"active": False, "breach_unit": 999999}, 6.0, 4.5, 1.7, 2.8, [0.1] * 192)[0]
      == "Full charge scheduled")
_fs_now = datetime(2026, 10, 26, 2, 30)   # unit 10 of the day; tomorrow's units go on past 96
_fs_full2 = {**_fs_full, "start_unit": 12, "end_unit": 14,
             "blocks": [{"start_unit": 12, "end_unit": 14, "kwh": 0.8, "target_level_kwh": 5.0, "rates": [0.4, 0.4]},
                        {"start_unit": 21, "end_unit": 23, "kwh": 0.8, "target_level_kwh": 6.0, "rates": [0.4, 0.4]}]}
check("full charge quarters: every block from now on",
      plans.full_charge_units(_fs_full2, 10) == {12: 0.4, 13: 0.4, 21: 0.4, 22: 0.4}
      and plans.full_charge_units(_fs_full2, 13) == {13: 0.4, 21: 0.4, 22: 0.4}
      and plans.full_charge_units({**_fs_full2, "phase": "holding"}, 10) == {})
_fs_fc = plans.with_full_charge([5.0] * 6, _fs_full2, 10, _fs_now)
check("the forecast with the full charge in it: each block from its hour on (03:00 hour: +0.8, 05:00 hour: +0.8 more)",
      [round(v, 2) for v in _fs_fc] == [5.0, 5.8, 5.8, 6.6, 6.6, 6.6])
check("the adjusted forecast counts every full charge block, not just the first",
      [round(v, 2) for v in plans.compose_forecast_adjusted([5.0] * 6, {"active": False}, {"active": False}, 10, _fs_now,
                                                            full=_fs_full2, upper_limit_kwh=15.0)] == [5.0, 5.8, 5.8, 6.6, 6.6, 6.6])
_fs_full3 = {**_fs_full2, "planned_kwh": 1.6}
_fs_card3 = display.card_plans(_fs_full3, {"active": False}, {"active": False}, {"active": False}, {"active": False}, 10,
                               _fs_now, 3.7, 15.0)["buy"]
check("card: a scheduled full charge shows this session (1.6 kWh -> 6 kWh = 40%), not '-> 100%'",
      _fs_card3["energy_kwh"] == 1.6 and _fs_card3["target_level_kwh"] == 6.0 and _fs_card3["target_soc_percent"] == 40.0
      and _fs_card3["more_blocks"] == 1)
_fs_card4 = display.card_plans(_fs_full3, {"active": False}, {"active": False}, {**_fs_low, "start_unit": 10, "end_unit": 12, "target_kwh": 1.0,
                               "effective_charge_per_unit": 0.4}, {"active": False}, 10, _fs_now, 3.7, 15.0)["buy"]
check("card: a low charge that starts before the scheduled full charge is the one shown", _fs_card4["source"] == "low_charge")

# 2026.10.34: the rest of a charge in blocks (follow-up) - a dip that only
# reaches into the Safety buffer comes with the next charge when that fits,
# instead of forcing a block of its own before it
_rf_now = datetime(2026, 10, 26, 23, 0)
_rf_price = [0.30] * 192
for _u in (116, 117, 118, 119):
    _rf_price[_u] = 0.08          # 05:00-06:00
for _u in range(144, 168):
    _rf_price[_u] = 0.05          # 12:00-18:00
# 12.2 kWh, into the buffer (9 + 3) overnight down to 11.2 at 08:00, the sun lifts it, below 9 again from 18:00
_rf_net = [-0.1] * 10 + [0.5] * 4 + [-0.1] * 2 + [-1.0] * 30 + [0.0] * 40
def _rf(prev, floor):
    fc = forecasting.build_battery_forecast(_rf_net, 12.2, _rf_now, 7.0, 7.0, 1.0, 1.0)
    rates = forecasting.grid_charge_rates(_rf_net, _rf_now, 7.0, 7.0, 192, 1.0, 1.0)
    return plans.compute_low_charge_plan(prev, 92, fc, _rf_now, 7.0, 9.0, 2.0, 30.0, [0.5] * 121, _rf_price, 48, 12.2,
                                         high_threshold_kwh=31.5, charge_rates=rates, charge_buffer_kwh=3.0,
                                         min_charge_units=2, floor_kwh=floor)
_rf_follow = {"active": False, "follow_up_until": int(_rf_now.timestamp()) + 1800}
for _rf_floor in (1.5, None):
    _rf_p = _rf(_rf_follow, _rf_floor)
    check(f"follow-up (floor {_rf_floor}): the buffer dip at 08:00 comes with the midday charge - no block before it",
          _rf_p["active"] and min(b["start_unit"] for b in _rf_p["blocks"]) >= 144
          and _rf_p["blocks"] == _rf(None, 1.5)["blocks"])

# 2026.10.35: the state-of-charge correction per car, from finished charges
_sc = [{"car": "c1", "planned": 10.0, "actual": 11.0, "used": True} for _ in range(2)]
check("soc correction: below three used samples the factor is 1.0",
      ev.soc_factor(_sc, "c1") == (1.0, 2) and ev.soc_long_term(_sc, "c1") is None)
_sc3 = _sc + [{"car": "c1", "planned": 20.0, "actual": 23.0, "used": True}, {"car": "c2", "planned": 10.0, "actual": 5.0, "used": True},
              {"car": "c1", "planned": 10.0, "actual": 30.0, "used": False}]
check("soc correction: from three on the energy charged over the energy planned (45 / 40), per car, unused samples left out",
      ev.soc_factor(_sc3, "c1") == (1.125, 3) and ev.soc_factor(_sc3, "c2") == (1.0, 1))
check("soc correction: kept within 0.7-1.5, over the last ten used samples",
      ev.soc_factor([{"car": "c1", "planned": 10.0, "actual": 20.0, "used": True}] * 3, "c1")[0] == 1.5
      and ev.soc_factor([{"car": "c1", "planned": 10.0, "actual": 20.0, "used": True}] * 5
                        + [{"car": "c1", "planned": 10.0, "actual": 11.0, "used": True}] * 10, "c1") == (1.1, 15))
check("soc correction: a new sample counts when it isn't too small or too far off (before a long-term average: 0.6-1.6)",
      ev.soc_sample_used([], "c1", 10.0, 11.0) == (True, None) and ev.soc_sample_used([], "c1", 2.0, 2.2) == (False, "small")
      and ev.soc_sample_used([], "c1", 10.0, 17.0) == (False, "outlier"))
check("soc correction: once there's a long-term average a sample more than 25% off it doesn't count (avg 1.125: 1.45 out, 1.3 in)",
      ev.soc_sample_used(_sc3, "c1", 10.0, 14.5) == (False, "outlier") and ev.soc_sample_used(_sc3, "c1", 10.0, 13.0) == (True, None))
check("soc correction: the energy from a state of charge follows the factor (60 kWh x 1.1, 40 -> 80 %: 26.4 kWh)",
      evc.needed_kwh({**_vcar, "kwh_factor": 1.1}, 40) == 26.4 and evc.needed_kwh(_vcar, 40) == 24.0
      and ev.charge_capacity({**_vcar, "kwh_factor": 1.1}) == 66.0 and ev.charge_capacity({"capacity_kwh": None}) is None
      and ev.apply_car({"kwh": 0, "start_soc": 40, "target_soc": 80}, {**_vcar, "kwh_factor": 1.1})["kwh"] == 26.4)
# the runtime: SOC 40 given, the car finishes (the charger says "charged") with 26 kWh in -> a sample
_vrtS = ev_runtime.EvRuntime()
_vrtS.morning_day = "2026-11-03"
_vS = lambda c, st="connected", pw=0.0: {**_vin(c, st), "power_w": pw}
_vrtS.update(_vconf, _vn, _ams2, 6, [0.0] * 121, 0.0, 500.0, victron=_vS(True))
_tokS = _vrtS.flow["token"]
_vrtS.answer(_tokS, "choice=asap", None, int(_vn.timestamp()))
_vrtS.answer(_tokS, "soc", "40", int(_vn.timestamp()))
check("soc correction: the state of charge given keeps what it said without the correction (24 kWh)",
      _vrtS.flow["need_raw"] == 24.0 and _vrtS.flow["need_kwh"] == 24.0)
_vrtS.flow["applied"] = {"mode": "manual", "charge": True, "current": 16}
_vrtS.update(_vconf, _vn + timedelta(hours=2), _ams2, 6, [0.0] * 121, 0.0, 513.0, victron=_vS(True, "charging", 11000.0))
check("soc correction: no sample while it's still charging", _vrtS.soc_samples == [])
_vrtS.update(_vconf, _vn + timedelta(hours=3), _ams2, 6, [0.0] * 121, 0.0, 526.0, victron=_vS(True, "charged"))
check("soc correction: the charger says 'charged' -> a sample: 26 kWh in against 24 planned",
      len(_vrtS.soc_samples) == 1 and _vrtS.soc_samples[0]["actual"] == 26.0 and _vrtS.soc_samples[0]["planned"] == 24.0
      and _vrtS.soc_samples[0]["used"] and _vrtS.soc_samples[0]["how"] == "charged" and _vrtS.flow["sampled"])
_vrtS.update(_vconf, _vn + timedelta(hours=4), _ams2, 6, [0.0] * 121, 0.0, 526.0, victron=_vS(True, "charged"))
check("soc correction: one sample per charge", len(_vrtS.soc_samples) == 1)
# switched on but nothing going in for a quarter of an hour = full too
_vrtI = ev_runtime.EvRuntime()
_vrtI.morning_day = "2026-11-03"
_vrtI.update(_vconf, _vn, _ams2, 6, [0.0] * 121, 0.0, 500.0, victron=_vS(True))
_tokI = _vrtI.flow["token"]
_vrtI.answer(_tokI, "choice=asap", None, int(_vn.timestamp()))
_vrtI.answer(_tokI, "soc", "60", int(_vn.timestamp()))
_vrtI.flow["applied"] = {"mode": "manual", "charge": True, "current": 16}
_vrtI.update(_vconf, _vn + timedelta(minutes=30), _ams2, 6, [0.0] * 121, 0.0, 506.0, victron=_vS(True, "charging", 3600.0))
_vrtI.update(_vconf, _vn + timedelta(hours=1), _ams2, 6, [0.0] * 121, 0.0, 512.5, victron=_vS(True, "connected", 0.0))
_vrtI.update(_vconf, _vn + timedelta(hours=1, minutes=10), _ams2, 6, [0.0] * 121, 0.0, 512.5, victron=_vS(True, "connected", 0.0))
check("soc correction: switched on, nothing going in - not yet after 10 minutes", _vrtI.soc_samples == [])
_vrtI.update(_vconf, _vn + timedelta(hours=1, minutes=16), _ams2, 6, [0.0] * 121, 0.0, 512.5, victron=_vS(True, "connected", 0.0))
check("soc correction: ... after 15 minutes it's a sample (12.5 kWh in against 12 planned)",
      len(_vrtI.soc_samples) == 1 and _vrtI.soc_samples[0]["how"] == "idle" and _vrtI.soc_samples[0]["actual"] == 12.5)
# with three samples the factor is used for the next state of charge
_vrtF = ev_runtime.EvRuntime()
_vrtF.morning_day = "2026-11-03"
_vrtF.soc_samples = [{"car": "c1", "planned": 20.0, "actual": 22.0, "used": True}] * 3
_tF, _aF = _vrtF.update(_vconf, _vn, _ams2, 6, [0.0] * 121, 0.0, 500.0, victron=_vS(True))
_vrtF.answer(_vrtF.flow["token"], "choice=asap", None, int(_vn.timestamp()))
_vrtF.answer(_vrtF.flow["token"], "soc", "40", int(_vn.timestamp()))
check("soc correction: three samples at 1.1 -> SOC 40 needs 26.4 kWh (the sample keeps 24), and the card gets the factor",
      _vrtF.flow["need_kwh"] == 26.4 and _vrtF.flow["need_raw"] == 24.0
      and _aF["cars"][0]["kwh_factor"] == 1.1 and _aF["cars"][0]["kwh_factor_sessions"] == 3
      and _vrtF.as_store()["soc_samples"] == _vrtF.soc_samples)

# (2026.12.22) a car that takes less than asked: planned with what it takes, told when it isn't done in time
_sln = datetime(2026, 11, 9, 22, 35, tzinfo=_ams2)
_slconf = {"phases": 1, "min_current": 6, "max_current": 16, "predict": False,
           "cars": [{"id": "c1", "name": "Auto", "capacity_kwh": 20.0, "target_soc": 80.0, "efficiency": 100.0}]}


def _sl_night(takes, soc=10, minutes=630, language="nl", stop=None, choice="deadline", target_soc=80):
    """A night "full by 08:45", a cycle a minute. `takes(kW asked)`: what the car takes then.
    [(minute, message)], the current asked for per hour, the runtime, kWh in and the last attribute."""
    rt, kwh, said, amps, attr = ev_runtime.EvRuntime(), 0.0, [], [], None
    rt.morning_day = "2026-11-10"
    rt.log_since = int(_sln.timestamp())
    asked = 0.0
    for m in range(minutes):
        now = _sln + timedelta(minutes=m)
        kw = takes(asked) if stop is None or m < stop else 0.0
        kwh += kw / 60
        _, attr = rt.update(_slconf, now, _ams2, 6, [-0.5] * 121, kw * 1000, 500.0 + kwh, victron={
            "connected": True, "status": "charging" if kw else "connected", "entry_id": "e1", "language": language, "notify": True,
            "notify_services": ["x"], "prices": [0.2] * 192, "price_start": int(_sln.replace(hour=0, minute=0).timestamp()),
            "power_w": kw * 1000, "mode": "manual", "set_current": 16, "auto": True})
        said += [(m, o["payload"]["message"]) for o in rt.outbox]
        if m == 0:
            rt.set_plan({"choice": choice, "soc": soc, "target_soc": target_soc, **({"day": "tomorrow", "hour": "08:45"} if choice == "deadline" else {})},
                        int(now.timestamp()))
        target = evc.charger_target(rt.flow, int(now.timestamp()), 6, 16)
        asked = target["current"] * 0.23 if target and target["mode"] == "manual" else 0.0
        if m % 60 == 30:
            amps.append(target["current"] if asked else 0)
    return said, amps, rt, kwh, attr


_sl_tick = []
_sl_about = lambda said: [(m, t) for m, t in said if "in plaats van" in t or "geen stroom" in t]  # noqa: E731
_sl_said, _sl_amps, _sl_rt, _sl_kwh, _sl_at = _sl_night(lambda kw: min(kw, 1.15), minutes=120)
_sl_msg = _sl_about(_sl_said)
print("  ", _sl_msg)
check("slow car: stuck at 1.15 kW - the current goes up at once, and it's told once when the full one doesn't help",
      _sl_amps[1] >= 12 and len(_sl_msg) == 1 and _sl_msg[0][0] <= 65 and "1,2 kW" in _sl_msg[0][1]
      and "3,7 kW" in _sl_msg[0][1] and "08:45" in _sl_msg[0][1])
_sl_ses = _sl_at["charger"]["session"]
_sl_said2, _sl_amps2, _, _, _ = _sl_night(lambda kw: min(kw, 1.15), soc=0, target_soc=92, minutes=90)
print("  ", [m for m, _ in _sl_about(_sl_said2)], _sl_amps2)
check("slow car: with more to go (18.4 kWh) it's told within the hour", len(_sl_about(_sl_said2)) == 1 and _sl_about(_sl_said2)[0][0] <= 60)
check("slow car: the end on the card is the real one, with why",
      _sl_ses["slow"]["kw"] < 1.3 and _sl_ses["tight"]
      and abs((datetime.fromisoformat(_sl_ses["end"]) - _sln).total_seconds() / 3600 - 14 / 1.15) < 0.6)
_sl_said, _sl_amps, _sl_rt, _sl_kwh, _ = _sl_night(lambda kw: kw * 0.6)
check("slow car: one that takes 60 % of every current is done in time at a higher one, nothing is told",
      _sl_kwh >= 13.9 and not _sl_about(_sl_said) and _sl_rt.flow["done"])
_sl_said, _sl_amps, _sl_rt, _sl_kwh, _ = _sl_night(lambda kw: kw)
check("slow car: one that takes what's asked - nothing changes", _sl_kwh >= 13.9 and not _sl_about(_sl_said) and _sl_rt.flow["share"] == 1.0)
_sl_diag = _sl_rt.as_diag()
check("slow car: the diagnostics have what was asked and taken per quarter, and until when",
      len(_sl_diag["per_quarter"]) > 5 and _sl_diag["per_quarter"][0]["asked_kw"] == _sl_diag["per_quarter"][0]["kw"]
      and _sl_diag["per_quarter"][0]["deadline"] == int((_sln + timedelta(hours=10, minutes=10)).timestamp()))
_sl_said, _, _sl_rt, _, _sl_at = _sl_night(lambda kw: kw, minutes=120, stop=60)
check("slow car: nothing goes in any more halfway: told after a quarter of an hour, once",
      [60 + 14 <= m <= 60 + 17 for m, t in _sl_about(_sl_said) if "geen stroom" in t] == [True])
check("slow car: one that stopped isn't a slow one - its speed stays what it was", _sl_rt.flow["share"] == 1.0
      and _sl_at["charger"]["session"]["slow"]["kw"] == 0 and len(_sl_about(_sl_said)) == 1)
_sl_said, _, _sl_rt, _, _ = _sl_night(lambda kw: kw if kw and not 40 <= (_sl_tick.append(1) or len(_sl_tick)) < 48 else 0.0, minutes=100)
check("slow car: a pause of 8 minutes is no reason for a notice", not _sl_about(_sl_said) and _sl_rt.flow["share"] == 1.0 and not _sl_rt.flow["no_power"])
_sl_said, _, _, _, _sl_at = _sl_night(lambda kw: min(kw, 1.15), minutes=90, choice="asap")
check("slow car: as fast as possible has no time to miss - nothing told, but the real end on the card",
      not _sl_about(_sl_said) and abs((datetime.fromisoformat(_sl_at["sessions"][0]["end"]) - _sln).total_seconds() / 3600 - 14 / 1.15) < 0.6)
_sl_r2 = ev_runtime.EvRuntime()
_sl_r2.restore(_sl_rt.as_store())
check("slow car: kept over a restart", _sl_r2.speed_log == _sl_rt.speed_log and _sl_r2.flow["share"] == 1.0)

# 2026.10.36: a session added while a car is plugged in, starting before it's
# done, waits for it - it stays on the card and counts only from its end on
_wn = datetime(2026, 10, 27, 10, 5, tzinfo=_ams2)
_wconf = {"phases": 1, "min_current": 6, "max_current": 16, "predict": False, "cars": [_vcar]}
_wv = lambda c, st="connected", pw=0.0: {**_vin(c, st), "power_w": pw}
_wrt = ev_runtime.EvRuntime()
_wrt.morning_day = "2026-10-27"
_wrt.update(_wconf, _wn, _ams2, 6, [0.0] * 121, 0.0, 500.0, victron=_wv(True))
_wrt.answer(_wrt.flow["token"], "choice=asap", None, int(_wn.timestamp()))
_wrt.answer(_wrt.flow["token"], "soc", "50", int(_wn.timestamp()))   # 18 kWh at 3.68 kW: until about 15:00
_wt0, _wa0 = _wrt.update(_wconf, _wn, _ams2, 6, [0.0] * 121, 0.0, 500.0, victron=_wv(True, "charging", 3600.0))
_wid = _wrt.save(None, {"start": int(_wn.replace(hour=12, minute=0).timestamp()), "kwh": 10.0, "mode": "fixed", "current_a": 16,
                        "car": "c1"}, int(_wn.timestamp()))
_wt1, _wa1 = _wrt.update(_wconf, _wn, _ams2, 6, [0.0] * 121, 0.0, 500.0, victron=_wv(True, "charging", 3600.0))
_wfl = next(x for x in _wa1["sessions"] if x["running"])
_wnew = next(x for x in _wa1["sessions"] if x["id"] == _wid)
check("waiting session: shown at its own start (12:00), counts from the plugged-in car's end on, never on top of it",
      _wnew["waits"] and _wnew["start"].endswith("12:00:00+01:00") and _wnew["waits_until"] == _wfl["end"]
      and max(_wt1) <= 3.69 and abs(sum(_wt1) - sum(_wt0) - 10.0) < 0.05)
_wt2, _wa2 = _wrt.update(_wconf, _wn.replace(hour=14, minute=30), _ams2, 6, [0.0] * 121, 0.0, 515.6,
                         victron=_wv(True, "charging", 3600.0))
check("waiting session: not dropped two hours past its start while the car is still plugged in",
      any(x["id"] == _wid and x["waits"] for x in _wa2["sessions"]))
_wt3, _wa3 = _wrt.update(_wconf, _wn.replace(hour=15, minute=20), _ams2, 6, [0.0] * 121, 0.0, 518.0, victron=_wv(False, "disconnected"))
check("waiting session: at unplugging it starts then (15:00), so the next car plugged in takes it over",
      [x["start"][11:16] for x in _wa3["sessions"] if x["id"] == _wid] == ["15:00"] and not _wa3["sessions"][0]["waits"])

# 2026.10.36: a car's charge efficiency (default 90 %): the energy the charger
# delivers (from the house battery or the grid) for what goes into the battery
_ecar = {"id": "c1", "name": "Tiguan", "capacity_kwh": 60.0, "target_soc": 80}
check("charge efficiency: default 90 % - 40 -> 80 % of 60 kWh = 24 kWh into the battery, 26.67 kWh from the charger",
      ev.car_efficiency(_ecar) == 0.9 and evc.needed_kwh(_ecar, 40) == 26.67
      and abs(ev.charge_capacity(_ecar) - 66.667) < 0.01)
check("charge efficiency: per car (85 %: 28.24 kWh), and the correction comes on top of it (x1.05 at 90 %: 28 kWh)",
      evc.needed_kwh({**_ecar, "efficiency": 85}, 40) == 28.24 and evc.needed_kwh({**_ecar, "kwh_factor": 1.05}, 40) == 28.0)
_es = [{"car": "c1", "planned": 24.0, "actual": 27.0, "used": True}] * 3
check("charge efficiency: the correction is measured on top of it (27 kWh in for 24 into the battery at 90 %: x1.013)",
      abs(ev.soc_factor(_es, "c1", 0.9)[0] - 1.0125) < 0.001 and ev.soc_factor(_es, "c1", 1.0) == (1.125, 3)
      and abs(ev.charge_capacity({**_ecar, "kwh_factor": 1.0125}) * 0.4 - 27.0) < 0.01)
check("charge efficiency: a sample's deviation is judged on top of it too (26.67 kWh at 90 % = exactly as planned)",
      ev.soc_sample_used(_es, "c1", 24.0, 26.67, 0.9) == (True, None) and ev.soc_sample_used([], "c1", 24.0, 40.0, 0.9) == (True, None)
      and ev.soc_sample_used([], "c1", 24.0, 44.0, 0.9) == (False, "outlier"))

# 2026.10.37: the Victron charger - a session really starts at "charging" with
# power; a "charged" before that doesn't end it; unplugged without charging it
# wasn't a session; a finished one stays "completed" 6 hours after unplugging
_gn = datetime(2026, 10, 28, 17, 59, tzinfo=_ams2)
_grt = ev_runtime.EvRuntime()
_grt.morning_day = "2026-10-28"
_gplan = _grt.save(None, {"start": int(_gn.replace(hour=18, minute=0).timestamp()), "kwh": 6.0, "mode": "fixed", "current_a": 16,
                          "car": "c1"}, int(_gn.timestamp()))
_gv = lambda st, pw=0.0, c=True: {**_vin(c, st), "power_w": pw}
_grt.update(_wconf, _gn, _ams2, 6, [0.0] * 121, 0.0, 500.0, victron=_gv("waiting_for_start"))
check("plugged in during a planned session: taken over, not charging yet",
      _grt.flow["adopted"] == _gplan and not _grt.flow["charging_seen"] and _grt.flow["choice"] == "asap")
_grt.update(_wconf, _gn + timedelta(minutes=1), _ams2, 6, [0.0] * 121, 0.0, 500.0, victron=_gv("charged"))
check("the charger passes 'charged' right after plugging in: the session doesn't end", not _grt.flow["done"])
_grt.update(_wconf, _gn + timedelta(minutes=8), _ams2, 6, [0.0] * 121, 0.0, 500.2, victron=_gv("charging", 3600.0))
check("'charging' with power: now it really charges", _grt.flow["charging_seen"] == int((_gn + timedelta(minutes=8)).timestamp()))
_grt.update(_wconf, _gn + timedelta(hours=2), _ams2, 6, [0.0] * 121, 0.0, 506.0, victron=_gv("charged"))
check("... and 'charged' after that ends it", _grt.flow["done"])
check("... about where expected (6 of 6 kWh): not 'stopped early'", _grt.flow.get("stopped_early") is None)
# 2026.11.21: the car stops itself at 2 of 6 kWh (a lower limit in the car): shown with what's left
_xrt = ev_runtime.EvRuntime()
_xrt.morning_day = "2026-10-28"
_xrt.save(None, {"start": int(_gn.replace(hour=18, minute=0).timestamp()), "kwh": 6.0, "mode": "fixed", "current_a": 16,
                 "car": "c1"}, int(_gn.timestamp()))
_xrt.update(_wconf, _gn, _ams2, 6, [0.0] * 121, 0.0, 500.0, victron=_gv("waiting_for_start"))
_xrt.update(_wconf, _gn + timedelta(minutes=8), _ams2, 6, [0.0] * 121, 0.0, 500.2, victron=_gv("charging", 3600.0))
_xrt.update(_wconf, _gn + timedelta(hours=1), _ams2, 6, [0.0] * 121, 0.0, 502.0, victron=_gv("charged"))
_xse = _xrt.flow.get("stopped_early")
_xatt = _xrt.update(_wconf, _gn + timedelta(hours=1, minutes=1), _ams2, 6, [0.0] * 121, 0.0, 502.0, victron=_gv("charged"))[1]
check("the car stops itself at 2 of 6 kWh: done, 'stopped early' with 4 kWh left - on the card",
      _xrt.flow["done"] and _xse is not None and _xse["left_kwh"] == 4.0
      and (_xatt.get("charger") or {}).get("session", {}).get("stopped_early") == _xse)
_gt, _ga = _grt.update(_wconf, _gn + timedelta(hours=3), _ams2, 6, [0.0] * 121, 0.0, 506.0, victron=_gv("disconnected", c=False))
_gdone = [x for x in _ga["sessions"] if x.get("completed")]
check("unplugged: on the card as completed with what went in (6 kWh), nothing of it in the forecast",
      len(_gdone) == 1 and _gdone[0]["charged_kwh"] == 6.0 and not _gdone[0]["running"] and sum(_gt) == 0.0 and len(_grt.log) == 1)
_gt2, _ga2 = _grt.update(_wconf, _gn + timedelta(hours=9, minutes=1), _ams2, 6, [0.0] * 121, 0.0, 506.0, victron=_gv("disconnected", c=False))
check("... until 6 hours after unplugging", not any(x.get("completed") for x in _ga2["sessions"]))
# plugged in, never charged, unplugged: no session after all, the planned one is back
_hrt = ev_runtime.EvRuntime()
_hrt.morning_day = "2026-10-28"
_hplan = _hrt.save(None, {"start": int(_gn.replace(hour=19, minute=0).timestamp()), "kwh": 6.0, "mode": "fixed", "current_a": 16,
                          "car": "c1"}, int(_gn.timestamp()))
_hrt.update(_wconf, _gn, _ams2, 6, [0.0] * 121, 0.0, 500.0, victron=_gv("waiting_for_start"))
_hsid = _hrt.flow["sid"]
_ht, _ha = _hrt.update(_wconf, _gn + timedelta(minutes=5), _ams2, 6, [0.0] * 121, 0.0, 500.0, victron=_gv("disconnected", c=False))
check("unplugged without ever charging: no session, no log entry, the planned 19:00 session is back",
      [x["id"] for x in _ha["sessions"]] == [_hplan] and _hrt.log == [] and not any(m["id"] == _hsid for m in _hrt.manual))
# without the Victron charger: the 09:00 question too; "no" switches the session off
_srt = ev_runtime.EvRuntime()
_sm = _srt.save(None, {"start": int(datetime(2026, 11, 3, 18, 0, tzinfo=_ams2).timestamp()), "kwh": 10.0, "mode": "fixed"},
                int(_m9.timestamp()))
_snot = {"entry_id": "E1", "language": "nl", "notify": True, "notify_services": ["mobile_app_x"]}
_srt.update(_vconf, _m9, _ams2, 6, [0.0] * 121, 0.0, 0.0, notify=_snot)
check("without the Victron charger: the 09:00 question about today's session",
      len(_srt.outbox) == 1 and "18:00" in _srt.outbox[0]["payload"]["message"] and _sm in _srt.morning)
_srt.answer(_srt.morning[_sm]["token"], f"m_no={_sm}", None, int(_m9.timestamp()))
_st, _sa = _srt.update(_vconf, _m9, _ams2, 6, [0.0] * 121, 0.0, 0.0, notify=_snot)
check("... 'no' switches it off: on the card, tick off, not in the forecast",
      [(x["id"], x["enabled"]) for x in _sa["sessions"]] == [(_sm, False)] and sum(_st) == 0.0)


# 2026.10.40: a charger without Victron - the car's energy during the house battery's running grid charge
# (until 02:30, now 01:15) comes from the grid: this hour's rest fully, the next hour half, then nothing
_eiw_now = datetime(2026, 10, 31, 1, 15)
_eiw = forecasting.ev_in_window([3.0, 3.0, 3.0, 0.0], _eiw_now, datetime(2026, 10, 31, 2, 30).timestamp())
check("ev in the charge window: the rest of this hour, half the next, nothing after", _eiw == [3.0, 1.5, 0.0, 0.0])


# ---------------------------------------------------------------------------
# 2026.10.41: the house from the grid at low prices instead of from the battery
# ---------------------------------------------------------------------------
_gu_now = datetime(2026, 10, 31, 20, 0)
_gu_rates = forecasting.grid_use_rates([-0.4, 0.5, -0.2], _gu_now, 96 + 24, 0.9, None)
check("grid use: what the battery would give the house per quarter, nothing in a solar hour",
      abs(_gu_rates[80] - 0.4 / 0.9 / 4) < 1e-4 and _gu_rates[84] == 0.0 and abs(_gu_rates[88] - 0.2 / 0.9 / 4) < 1e-4
      and _gu_rates[79] == 0.0)
# the Energy dashboard: the house's losses are in its usage - only the grid's own part counts them
_ce_dash = forecasting.grid_charge_rates([-0.4], _gu_now, 2.0, 5.0, 96, 0.9, 0.9, house_efficiency=(1.0, 1.0))
_ce_sens = forecasting.grid_charge_rates([-0.4], _gu_now, 2.0, 5.0, 96, 0.9, 0.9)
check("efficiency: with the Energy dashboard the house part counts as it is, the grid part at the charge efficiency",
      abs(_ce_dash[80] - ((2.0 - 0.4) * 0.9 + 0.4) / 4) < 1e-4 and abs(_ce_sens[80] - ((2.0 - 0.4) * 0.9 + 0.4 / 0.9) / 4) < 1e-4)
# the scheduler: the battery would give the house 0.25 kWh a quarter; a charge adds 0.45. In a quarter the house
# from the grid always beats a charge (no losses); 2.4 kWh needed by unit 8 is more than the house takes (8 x 0.25):
# the house from the grid where the price is below the lowest one after the losses, charges on top
_gs_buy = [0.24] * 4 + [0.21] * 2 + [0.26] * 2
_gs_holds: list = []
_gs = plans._schedule_charge([(8, 2.4, True)], [0.45] * 8, _gs_buy, _gs_buy, 0, 8, 0.5, 0.9, 1, [], 0, 100.0,
                             hold_rates=[0.25] * 8, hold_factor=0.9, holds_out=_gs_holds)
check("grid use: the house from the grid at 0.24, the cheapest quarters charge on top, never both in a quarter; "
      "a hard need may take the house from the grid at 0.26 too (as of 2026.11.33): 0.26 x 0.9 beats charging there "
      "(0.26 / 0.9) once the 0.21 quarters are taken",
      _gs == [4, 5] and _gs_holds == [0, 1, 2, 3, 6, 7])   # (as of 2026.11.16 every cheap quarter: 0 too)
_gs_small: list = []
plans._schedule_charge([(8, 1.0, True)], [0.45] * 8, _gs_buy, _gs_buy, 0, 8, 0.5, 0.9, 1, [], 0, 100.0,
                       hold_rates=[0.25] * 8, hold_factor=0.9, holds_out=_gs_small)
check("grid use: a small need - only the house from the grid (as of 2026.11.16 every quarter under the limit), no charge",
      _gs_small == [0, 1, 2, 3, 4, 5])
_gs_cap: list = []
plans._schedule_charge([(8, 1.4, True)], [0.0] * 8, _gs_buy, _gs_buy, 0, 8, 0.5, 0.9, 1, [9.6, 9.6], 0, 10.0,
                       hold_rates=[0.25] * 8, hold_factor=0.9, holds_out=_gs_cap)
check("grid use: never so the battery goes over 100 % later (0.4 kWh room: one quarter of 0.25)", len(_gs_cap) == 1)
_gs_none: list = []
plans._schedule_charge([], [0.45] * 8, _gs_buy, _gs_buy, 0, 8, 0.5, 0.9, 1, [], 0, 100.0,
                       hold_rates=[0.25] * 8, hold_factor=0.9, holds_out=_gs_none)
check("grid use: only with a charge need", _gs_none == [])
_gf = plans._grid_use_fields([10, 13], [0.25] * 11 + [0.0, 0.0] + [0.25] * 5)
check("grid use: a short solar gap between two grid quarters comes along (at 0 kWh)",
      _gf["grid_units"] == [10, 11, 12, 13] and _gf["grid_unit_kwh"] == [0.25, 0.0, 0.0, 0.25] and _gf["grid_kwh"] == 0.5
      and plans._grid_use_fields([10, 13], [0.25] * 18)["grid_units"] == [10, 13])
# the low charge plan with it: a battery draining at night, flat prices, cheapest tomorrow 12:00
_glp_now = datetime(2026, 10, 31, 20, 0)
_glp_net = [-0.4] * 40
_glp_fc = forecasting.build_battery_forecast(_glp_net, 6.0, _glp_now, 3.0, 3.0, 1.0, 1.0)
_glp_price = [0.24] * 96 + [0.24] * 48 + [0.20] * 8 + [0.24] * 40
_glp_rates = forecasting.grid_charge_rates(_glp_net, _glp_now, 2.0, 3.0, 192, 0.9, 0.9, house_efficiency=(1.0, 1.0))
_glp_holds = forecasting.grid_use_rates(_glp_net, _glp_now, 192, 1.0, 3.0)
_glp = plans.compute_low_charge_plan(None, 80, _glp_fc, _glp_now, 2.0, 3.0, 0.5, 10.0, [0.4] * 121, _glp_price, 48, 6.0,
                                     charge_efficiency=0.9, discharge_efficiency=0.9, charge_rates=_glp_rates,
                                     min_charge_units=1, hold_rates=_glp_holds, hold_factor=0.9)
check("grid use: flat prices - the house from the grid tonight, no charge at the same price",
      len(_glp.get("grid_units", [])) > 0 and min(_glp["grid_units"]) >= 80
      and all(_glp_price[u] == 0.20 for b in _glp.get("blocks", []) for u in range(b["start_unit"], b["end_unit"])))
_glp_st = plans.compute_system_status_and_action(0, 0, _glp["grid_units"][0], {"active": False}, {"active": False},
                                                 {"active": False}, _glp, {"active": False}, 6.0, 3.0, 2.0, 3.0, _glp_price)
check("grid use: the status says so, with its own action", _glp_st == ("House from grid", "grid_use"))
_glp_adj = plans.with_grid_use(_glp_fc, _glp, 80, _glp_now)
check("grid use: the forecast keeps what the house took from the grid",
      abs(_glp_adj[-1] - _glp_fc[-1] - _glp["grid_kwh"]) < 0.01)
_glp_win = display.grid_use_windows(_glp, 80, _glp_now)
check("grid use: windows for the price chart", _glp_win and _glp_win[0]["start"].startswith("2026-10-31T"))


# 2026.10.41: solar export expected, for the charts - the Status rule on the forecast
_sx_now = datetime(2026, 10, 31, 10, 0)
_sx_price = [0.2] * 40 + [0.30, 0.29, 0.28, 0.27] + [0.25] * 8 + [0.22] * 44
_sx_units = plans.solar_export_units([0.5, 1.0, 1.5, -0.2] + [0.0] * 20, 40, _sx_now, 52, _sx_price)
check("solar export expected: solar left over, full later today, the price above every price until then",
      _sx_units == [40, 41, 42, 43, 51] and plans.solar_export_units([0.5] * 24, 40, _sx_now, None, _sx_price) == []
      and plans.solar_export_units([0.5] * 24, 40, _sx_now, None, _sx_price,
                                   neg={"active": True, "solar_export_start_unit": 44, "solar_export_end_unit": 46}) == [44, 45])
_sx_win = display.unit_windows(_sx_units, {}, 40, _sx_now)
check("solar export expected: windows 10:00-11:00 and 12:45-13:00", len(_sx_win) == 2 and _sx_win[0]["start"].startswith("2026-10-31T10:00")
      and _sx_win[0]["stop"].startswith("2026-10-31T11:00"))


# 2026.10.44: the Dutch translation has exactly the keys of the English one, with the same placeholders
import json as _json, re as _re
_tr_dir = os.path.join(os.path.dirname(__file__), "..", "custom_components", "ess_manager")
_tr_en = _json.load(open(os.path.join(_tr_dir, "translations", "en.json")))
_tr_nl = _json.load(open(os.path.join(_tr_dir, "translations", "nl.json")))
_tr_bad = []
def _tr_walk(a, b, path):
    if isinstance(a, dict):
        if not isinstance(b, dict) or set(a) != set(b):
            _tr_bad.append(path); return
        for k in a:
            _tr_walk(a[k], b[k], path + "/" + k)
    elif isinstance(a, str):
        if not isinstance(b, str) or set(_re.findall(r"\{\w+\}", a)) != set(_re.findall(r"\{\w+\}", b)):
            _tr_bad.append(path)
_tr_walk(_tr_en, _tr_nl, "")
check("translations: nl.json has the keys and placeholders of en.json", not _tr_bad)


# 2026.10.44: sensors that stop updating
_sw = sensor_watch.SensorWatch()
check("sensor watch: a sensor that only reports changes is never stale",
      not _sw.stale("sensor.soc", 1000.0, 1000.0, 5000.0, 600))
check("sensor watch: reported later than updated - it reports regularly, fresh",
      not _sw.stale("sensor.soc", 1100.0, 1000.0, 1200.0, 600) and _sw.is_periodic("sensor.soc"))
check("sensor watch: a regular reporter silent for 11 minutes is stale, a new report ends it",
      _sw.stale("sensor.soc", 1100.0, 1000.0, 1100.0 + 660, 600)
      and not _sw.stale("sensor.soc", 1800.0, 1000.0, 1810.0, 600))
_sw.stale("sensor.p", 10.0, 5.0, 10.0, 120)   # reports regularly
for _i in range(3):
    _sw.loop_step("sensor.p", 0.1 * _i, 0.1 * (_i + 1), -800.0, 20.0 + 15 * _i)
check("sensor watch: 3 steps flat - not yet", not _sw.stuck("sensor.p", -800.0))
_sw.loop_step("sensor.p", 0.3, 0.4, -800.0, 20.0 + 45)   # no new report: a slow poller, not counted
check("sensor watch: a step without a new report doesn't count for a regular reporter", not _sw.stuck("sensor.p", -800.0))
_sw.loop_step("sensor.p", 0.4, 0.5, -800.0, 20.0 + 60)
_sw.loop_step("sensor.p", 0.5, 0.6, -800.0, 20.0 + 75)
check("sensor watch: the setpoint moved 4 times, the power exactly the same - stuck", _sw.stuck("sensor.p", -800.0))
check("sensor watch: stuck until the value changes", not _sw.stuck("sensor.p", -790.0) and not _sw.stuck("sensor.p", -800.0))
_sw2 = sensor_watch.SensorWatch()
for _i in range(6):
    _sw2.loop_step("sensor.q", 0.1 * _i, 0.1 * (_i + 1), 0.0, 1.0)
for _i in range(6):
    _sw2.loop_step("sensor.r", 0.5, 0.5, 900.0, 1.0)
check("sensor watch: not at 0 W (a full battery takes nothing), not when the setpoint holds still",
      not _sw2.stuck("sensor.q", 0.0) and not _sw2.stuck("sensor.r", 900.0))
for _i in range(4):
    _sw2.loop_step("sensor.s", 0.1 * _i, 0.1 * (_i + 1), 900.0, 1.0)
_sw2_three = _sw2.stuck("sensor.s", 900.0)
_sw2.loop_step("sensor.s", 0.4, 0.5, 900.0, 1.0)
check("sensor watch: a sensor that only reports changes - 4 setpoint steps after the first reading without a change",
      not _sw2_three and _sw2.stuck("sensor.s", 900.0))


# 2026.10.44: prices including taxes - the line learned from a supplier sensor
import math as _pm
from datetime import date as _pdate
_pi_raw = [0.25 + 0.06 * _pm.sin(i / 7.0) for i in range(200)]
_pi_m = price_incl.PriceModel()
for _i in range(95):
    _pi_m.add(1_800_000_000 + 900 * _i, _pi_raw[_i], 1.21 * _pi_raw[_i] + 0.131 + (0.0004 if _i % 2 else -0.0004))
check("price incl: still learning before a day of quarters", _pi_m.model is None and _pi_m.attribute()["status"] == "learning")
_pi_m.add(1_800_000_000 + 900 * 95, _pi_raw[95], 1.21 * _pi_raw[95] + 0.131)
_pi_at = _pi_m.attribute()
check("price incl: a day of quarters - the line a = 1.21, b = 0.131",
      _pi_at["status"] == "ready" and abs(_pi_at["a"] - 1.21) < 0.005 and abs(_pi_at["b"] - 0.131) < 0.002)
for _i in range(96, 100):
    _pi_m.add(1_800_000_000 + 900 * _i, _pi_raw[_i], 1.21 * _pi_raw[_i] + 0.151)
check("price incl: the energy tax up 2 ct - 4 quarters off the line, it follows (same a)",
      abs(_pi_m.model["b"] - 0.151) < 0.002 and _pi_m.model["a"] == _pi_at["a"] and len(_pi_m.samples) == 4)
_pi_m.add(1_800_000_000 + 900 * 99, 0.9, 9.9)
check("price incl: a quarter twice is noted once", len(_pi_m.samples) == 4)
_pi_f = price_incl.PriceModel()
for _i in range(120):
    _pi_f.add(1_800_000_000 + 900 * _i, 0.25 + 0.001 * (_i % 3), 0.43)
check("price incl: flat prices - no line, says why", _pi_f.model is None and _pi_f.attribute()["status"] == "flat_prices")
_pi_h = price_incl.PriceModel()
for _i in range(160):
    _hour = [_pi_raw[(_i // 4) * 4 + k] for k in range(4)]
    _pi_h.add(1_800_000_000 + 900 * _i, _pi_raw[_i] + (0.02 if _i % 2 else -0.02), 1.21 * sum(_hour) / 4 + 0.131)
check("price incl: a supplier with hourly prices - compared per hour",
      _pi_h.model is not None and _pi_h.model["resolution"] == "hour" and abs(_pi_h.model["a"] - 1.21) < 0.02)
check("price incl: ct/kWh and EUR/kWh", price_incl.to_eur_per_kwh(43.79, "ct/kWh") == 0.4379
      and price_incl.to_eur_per_kwh(0.4379, "€/kWh") == 0.4379 and price_incl.to_eur_per_kwh(float("nan"), "") is None)
_pi_line = price_incl.incl_line("manual", None, {"energy_tax": 0.0916, "purchase_fee": 0.0175, "vat_percent": 21})
check("price incl: manual - (price + fee + tax) x 1.21",
      abs(price_incl.apply_line([0.2], _pi_line)[0] - (0.2 + 0.0916 + 0.0175) * 1.21) < 1e-5
      and price_incl.incl_line("none", None, {}) is None and price_incl.incl_line("sensor", None, {}) is None)


# 2026.10.44: the spike margin is the real gain per kWh: sell - buy / (ce x de)
_sk_buy = [0.40] * 96 + [0.40] * 96
_sk_buy[110] = 0.30
_sk_sell = [0.25] * 96 + [0.25] * 96
_sk_sell[170] = 0.80
_sk_args = (0, _sk_sell, [10.0] * 49, [0.5] * 49, 3.0, 20.0, 20.0)
_sk_kw = dict(buy_price=_sk_buy, charge_efficiency=0.9, discharge_efficiency=0.9, today_units=96)
_sk_a = plans.compute_spike_plan(None, *_sk_args, 0.40, 3.0, 3.0, None, 1.0, **_sk_kw)
_sk_b = plans.compute_spike_plan(None, *_sk_args, 0.45, 3.0, 3.0, None, 1.0, **_sk_kw)
check("spike: 0.80 sold, 0.30 bought / 0.81 = 0.43 gained - above a margin of 0.40, not above 0.45",
      _sk_a.get("active") and _sk_a["low_price_unit"] == 110 and _sk_a["high_price_unit"] == 170 and not _sk_b.get("active"))


# 2026.11.0: what the battery saves - per 5-minute slot, with and without the battery
import asyncio as _sa
from datetime import timezone as _stz
_s_src = {"import": ["imp"], "export": ["exp"], "battery_charge": ["ch"], "battery_discharge": ["dis"]}
_s_d0 = 1_800_000_000 - 1_800_000_000 % 86400
def _s_stats(day0, quarters=96, cheap_q=8, dear_q=72):
    st = {k: {} for k in ("imp", "exp", "ch", "dis")}
    for k in range(quarters * 3):
        t = day0 + k * 300
        q = k // 3
        house = 0.1   # 1.2 kW
        if q == cheap_q:          # the battery charges 1 kWh per slot from the grid
            st["imp"][t] = house + 1.0; st["ch"][t] = 1.0; st["exp"][t] = 0.0; st["dis"][t] = 0.0
        elif q == dear_q:         # and gives the house its 0.1 kWh
            st["imp"][t] = 0.0; st["ch"][t] = 0.0; st["exp"][t] = 0.0; st["dis"][t] = house
        else:
            st["imp"][t] = house; st["ch"][t] = 0.0; st["exp"][t] = 0.0; st["dis"][t] = 0.0
    return st
_s_buy = [0.20] * 96
_s_buy[8] = 0.10
_s_buy[72] = 0.40
_s_rows = savings.day_rows(_s_d0, 96, _s_d0 + 86400, _s_stats(_s_d0), _s_src, _s_buy, [0.15] * 96)
_s_tot = savings.total(_s_rows)
_s_p = savings.priced(_s_tot, (1.0, 0.0))
check("savings: with - 3 kWh bought at 0.10 for the battery, the dear quarter from the battery",
      abs(_s_p["import_with"] - (28.8 + 3.0 - 0.3)) < 1e-6 and abs(_s_p["import_without"] - 28.8) < 1e-6)
check("savings: without the battery the dear quarter is bought - 0.3 x 0.40 vs 3.0 x 0.10 = 0.18 less with",
      abs(_s_p["saving"] - (0.3 * 0.40 - 3.0 * 0.10)) < 1e-6)
_s_p2 = savings.priced(_s_tot, (1.21, 0.131))
check("savings: the line incl taxes is put on afterwards - the extra 2.7 kWh bought costs the fixed part too",
      abs(_s_p2["saving"] - (1.21 * (0.3 * 0.40 - 3.0 * 0.10) - 0.131 * 2.7)) < 1e-6)
_s_st = _s_stats(_s_d0)
for _k in list(_s_st["imp"])[:40]:
    del _s_st["imp"][_k]
check("savings: a day the statistics don't cover is skipped",
      savings.day_rows(_s_d0, 96, _s_d0 + 86400, _s_st, _s_src, _s_buy, [0.15] * 96) is None)
check("savings: the price of each quarter from the recorded states (a moment after it begins)",
      savings.quarter_prices([(_s_d0 - 50, 0.3), (_s_d0 + 905, 0.25), (_s_d0 + 2000, 0.2)], _s_d0, 3) == [0.3, 0.25, 0.25])
_s_data = savings.SavingsData()
async def _s_fetch(ids, start, end):
    out = {k: {} for k in ids}
    d = int(start.timestamp())
    while d < end.timestamp():
        for k, v in _s_stats(d).items():
            out[k].update(v)
        d += 86400
    return out
async def _s_prices(start, end):
    return [(start.timestamp(), 0.2)]
_s_now = datetime.fromtimestamp(_s_d0 + 3 * 86400 + 3600, tz=_stz.utc)
_sa.run(_s_data.async_fill(_s_now, 2, _s_src, _s_fetch, _s_prices, lambda p, ds: p))
check("savings: the finished days the recorder still has are filled in (2 days kept: 2 days)",
      sorted(_s_data.days) == [(_s_now.date() - timedelta(days=2)).isoformat(), (_s_now.date() - timedelta(days=1)).isoformat()])
_s_kept = savings.SavingsData()
async def _s_no_prices(start, end):
    return []   # the price sensor left out of the recorder
_s_y = (_s_now.date() - timedelta(days=1)).isoformat()
check("savings: today's prices are kept (once, the last 14 days)",
      _s_kept.note_prices(_s_y, [0.2] * 96) and not _s_kept.note_prices(_s_y, [0.2] * 96))
_sa.run(_s_kept.async_fill(_s_now, 2, _s_src, _s_fetch, _s_no_prices, lambda p, ds: p))
check("savings: without price history a day with kept prices is filled, one without is skipped - with the reason",
      list(_s_kept.days) == [_s_y] and list(_s_kept.skipped.values())[0].startswith("no price"))
_sa.run(_s_data.async_today(_s_now, _s_src, _s_fetch, [0.2] * 96, lambda p, ds: p))
_s_at = _s_data.attribute((1.0, 0.0))
check("savings: today so far, and the attribute per day",
      _s_at["today"] is not None and len(_s_at["days"]) == 2 and _s_at["history_days"] == 2 and len(_s_at["days"][0]) == 10)



# 2026.11.4: a "full by" charge takes dear quarters out of the house battery when it can be filled up again cheaper
_bt0 = 1_800_000_000 - 1_800_000_000 % 3600
_bpr = [0.40] * 8 + [0.20] * 40      # 2 dear hours now, then cheap
_bopt = evc.battery_option(_bt0, _bt0, [-0.5] * 12, _bt0 + 4 * 3600, 20.0, 9.0, 30.0, 6.0, 0.855)
check("battery option: the budget = the lowest level on the house alone above the floor, the room = max speed - house",
      abs(_bopt["budget_kwh"] - (20.0 - 4 * 0.5 - 9.0)) < 1e-6 and _bopt["room_kw"][0] == 5.5)
_bpl = evc.plan_deadline(_bt0, _bt0 + 2 * 3600, 4.0, [0.0] * 12, _bt0, [0.40] * 8, _bt0, 1.38, 3.68, None, 3.68, _bopt)
check("battery option: only the 2 dear hours to the deadline - the grid would cost 0.40, refilling later isn't known: grid",
      _bpl["battery_kwh"] == 0.0 and _bpl["grid_kwh"] == 4.0)
_bpl2 = evc.plan_deadline(_bt0, _bt0 + 2 * 3600, 4.0, [0.0] * 12, _bt0, _bpr, _bt0, 1.38, 3.68, None, 3.68, _bopt)
check("battery option: refilled later at 0.20 / 0.855 = 0.234 < 0.40 - out of the house battery, at the refill cost",
      _bpl2["battery_kwh"] == 4.0 and _bpl2["grid_kwh"] == 0.0 and _bpl2["windows"] == [] and _bpl2["battery_windows"]
      and abs(_bpl2["cost"] - 4.0 * 0.20 / 0.855) < 0.02)
_bsmall = dict(_bopt, budget_kwh=2.0)
_bpl3 = evc.plan_deadline(_bt0, _bt0 + 2 * 3600, 4.0, [0.0] * 12, _bt0, _bpr, _bt0, 1.38, 3.68, None, 3.68, _bsmall)
check("battery option: no more than the budget - the rest from the grid", _bpl3["battery_kwh"] <= 2.0 + 1e-6 and _bpl3["grid_kwh"] >= 2.0 - 1e-6)
_bnoroom = dict(_bopt, room_kw=[1.0] * 12)
_bpl4 = evc.plan_deadline(_bt0, _bt0 + 2 * 3600, 4.0, [0.0] * 12, _bt0, _bpr, _bt0, 1.38, 3.68, None, 3.68, _bnoroom)
check("battery option: not where the battery can't give the car's power next to the house", _bpl4["battery_kwh"] == 0.0)
check("victron: a battery window -> the charger on Manual (the grid setpoint isn't raised)",
      evc.charger_target({"choice": "deadline", "need_kwh": 4, "windows": [], "battery_windows": [[0, 900]], "plan": {"current_a": 16}}, 100, 6, 16)
      == {"mode": "manual", "charge": True, "current": 16, "why": "battery_window"})

# 2026.11.5: per charge window what goes in and what it costs (the charge plan in the EV card)
check("charge plan: kWh per window adds up to grid / battery, cost per window to the plan's cost",
      abs(sum(_bpl3["window_kwh"]) - _bpl3["grid_kwh"]) < 0.01 and abs(sum(_bpl3["battery_window_kwh"]) - _bpl3["battery_kwh"]) < 0.01
      and abs(sum(_bpl3["window_cost"]) + sum(_bpl3["battery_window_cost"]) - _bpl3["cost"]) < 0.02
      and len(_bpl3["window_kwh"]) == len(_bpl3["windows"]) and len(_bpl3["battery_window_kwh"]) == len(_bpl3["battery_windows"]))
check("charge plan: the last window only as far as needed", abs(sum(_fb["window_kwh"]) - _fb["grid_kwh"]) < 0.01)

# 2026.11.7: "full by" calm by preference - the lowest current at most 2 ct/kWh dearer than the cheapest plan
_cm_mon = [0.251,0.246,0.24,0.235,0.244,0.241,0.234,0.23,0.233,0.23,0.227,0.229,0.228,0.229,0.229,0.224,0.232,0.228,0.225,0.223,0.23,0.232,0.228,0.217,0.229,0.225,0.239,0.25,0.25,0.275,0.283,0.294,0.323,0.318,0.31,0.3,0.312,0.3,0.28,0.259,0.262,0.247,0.227,0.221,0.22,0.216,0.215,0.22,0.224,0.215,0.213,0.21,0.224,0.216,0.208,0.217,0.177,0.2,0.197,0.225,0.223,0.23,0.228,0.252,0.25,0.278,0.28,0.294,0.28,0.289,0.294,0.308,0.316,0.315,0.315,0.315,0.313,0.309,0.306,0.3,0.309,0.295,0.291,0.277,0.268,0.25,0.246,0.226,0.257,0.247,0.244,0.231,0.236,0.233,0.227,0.219]
_cm_tue = [0.22,0.216,0.21,0.207,0.217,0.211,0.207,0.204,0.204,0.219,0.219,0.222,0.223,0.223,0.223,0.222,0.223,0.223,0.224,0.225,0.218,0.22,0.221,0.232,0.222,0.247,0.274,0.282,0.293,0.3,0.3,0.303,0.325,0.306,0.291,0.287,0.306,0.283,0.264,0.235] + [0.24] * 56
_cm_ps = 1_793_574_000 - 1_793_574_000 % 900
_cm_now = _cm_ps + 19 * 3600
_cm = evc.plan_full_by(_cm_now, _cm_ps + 34 * 3600, 10.1, [0.0] * 40, _cm_now, _cm_mon + _cm_tue, _cm_ps, 1, 6, 16)
_cm16 = evc.plan_deadline(_cm_now, _cm_ps + 33 * 3600, 10.1, [0.0] * 40, _cm_now, _cm_mon + _cm_tue, _cm_ps,
                          evc.power_kw(6, 1), evc.power_kw(16, 1), None, evc.power_kw(16, 1))
check("full by calm: the night of 2-3 Nov (10.1 kWh, 1 phase, by 10:00): 6 A costs < 2 ct/kWh more than 16 A - calm",
      _cm["current_a"] == 6 and not _cm["tight"] and _cm["cost"] <= _cm16["cost"] + 0.02 * 10.1 + 1e-6 and _cm["cost"] > _cm16["cost"])
_cm_tight = evc.plan_full_by(_cm_now, _cm_ps + 27 * 3600, 10.1, [0.0] * 40, _cm_now, _cm_mon + _cm_tue, _cm_ps, 1, 6, 16)
check("full by calm: ... unless it doesn't fit - by 03:00 a higher current", _cm_tight["current_a"] > 6 and not _cm_tight["tight"])
_cm_b = evc.plan_full_by(_bt0, _bt0 + 3 * 3600, 4.0, [0.0] * 12, _bt0, _bpr, _bt0, 1, 6, 16, battery=_bopt)
check("full by calm: the dear quarters still out of the house battery when that's cheaper", _cm_b["battery_kwh"] > 0)

# 2026.11.7: with the house battery taking the evening peak, the car no longer has to be
# squeezed into the few cheap hours - calm, out of the battery first, then on in the night it fills up
_cb_ps = 1_800_000_000 - 1_800_000_000 % 86400
_cb_pr = [0.25] * 72 + [0.30] * 16 + [0.24] * 8 + [0.21] * 24 + [0.23] * 8 + [0.30] * 16 + [0.25] * 48
_cb_now, _cb_dl = _cb_ps + 18 * 3600, _cb_ps + 26 * 3600
_cb_bat = evc.battery_option(_cb_now, _cb_now, [-0.4] * 40, _cb_dl, 25.0, 10.5, 30.0, 6.0, 0.855)
_cb_grid = evc.plan_full_by(_cb_now, _cb_dl, 10.0, [0.0] * 40, _cb_now, _cb_pr, _cb_ps, 1, 6, 16)
_cb = evc.plan_full_by(_cb_now, _cb_dl, 10.0, [0.0] * 40, _cb_now, _cb_pr, _cb_ps, 1, 6, 16, battery=_cb_bat)
check("full by calm + battery: grid only 11 A (the peak or fast in the cheap hours); with the battery 7 A and cheaper",
      _cb_grid["current_a"] == 11 and _cb["current_a"] == 7 and _cb["cost"] < _cb_grid["cost"])
check("full by calm + battery: out of the battery in the evening peak first, then the grid in the night, done an hour early",
      _cb["battery_kwh"] > 4.0 and _cb["grid_kwh"] > 4.0 and abs(_cb["battery_kwh"] + _cb["grid_kwh"] - 10.0) < 0.01
      and _cb["battery_windows"][0][0] == _cb_now and _cb["battery_windows"][-1][1] <= _cb_ps + 22 * 3600
      and _cb["windows"][0][0] >= _cb_ps + 22 * 3600 and _cb["end"] <= _cb_dl - 3600)

# 2026.11.8: the battery's stock - energy put in counts on the day it comes out, at what it cost
_st_d0 = 1_800_000_000 - 1_800_000_000 % 86400
_st_src = {"import": ["i"], "export": ["e"], "battery_charge": ["c"], "battery_discharge": ["d"]}
def _st_day(d0, charge_q=None, solar_q=None, give_q=None):
    """house 0.1 kWh per slot; charge_q: 1 kWh per slot from the grid; solar_q: 1 kWh of sun per slot
    into the battery (and the house on the sun too); give_q: the battery gives the house"""
    st = {"i": {}, "e": {}, "c": {}, "d": {}}
    for k in range(288):
        t, q = d0 + k * 300, k // 3
        st["i"][t] = st["e"][t] = st["c"][t] = st["d"][t] = 0.0
        if charge_q is not None and charge_q <= q < charge_q + 4:
            st["i"][t] = 1.1; st["c"][t] = 1.0
        elif solar_q is not None and solar_q <= q < solar_q + 4:
            st["c"][t] = 1.0
        elif give_q is not None and give_q <= q < give_q + 4:
            st["d"][t] = 0.1
        else:
            st["i"][t] = 0.1
    return st
def _st_soc(d0, st, e0, ce=0.95, de=0.95):
    out, e = {}, e0
    for k in range(288):
        t = d0 + k * 300
        e += st["c"][t] * ce - st["d"][t] / de
        out[t] = e
    return out, e
_st_buy = [0.10] * 96
_st_buy[60:64] = [0.40] * 4
_st_sell = [0.05] * 96
_st_s1 = _st_day(_st_d0, charge_q=8)                 # night: 12 kWh from the grid at 0.10
_st_soc1, _st_e1 = _st_soc(_st_d0, _st_s1, 10.0)
_st_stock = {}
_st_r1 = savings.total(savings.day_rows(_st_d0, 96, _st_d0 + 86400, _st_s1, _st_src, _st_buy, _st_sell, None, _st_soc1, _st_stock, (0.95, 0.95)))
_st_p1 = savings.priced(_st_r1, (1.0, 0.0))
_st_old1 = _st_p1["cost_without"] - _st_p1["cost_with"]
check("stock: the day the battery is filled from the grid comes out at about 0 (not minus what was bought)",
      _st_old1 < -1.0 and abs(_st_p1["saving"]) < 0.01 and abs(_st_p1["stock"] - 1.2) < 0.01)
check("stock: started at the first state of charge, at the day's average buy price; then what's charged",
      abs(_st_stock["e"] - _st_e1) < 1e-6 and _st_stock["xg"] > 10.0)
_st_d1 = _st_d0 + 86400
_st_s2 = _st_day(_st_d1, give_q=60)                  # the dear hour (0.40) from the battery
_st_soc2, _st_e2 = _st_soc(_st_d1, _st_s2, _st_e1)
_st_avg = (_st_stock["xp"] + _st_stock["xs"]) / _st_stock["e"]
_st_r2 = savings.total(savings.day_rows(_st_d1, 96, _st_d1 + 86400, _st_s2, _st_src, _st_buy, _st_sell, None, _st_soc2, _st_stock, (0.95, 0.95)))
_st_p2 = savings.priced(_st_r2, (1.0, 0.0))
_st_out = (_st_e1 - _st_e2) * _st_avg
check("stock: the day it's given back gets the price saved minus what it cost (losses included)",
      abs(_st_p2["saving"] - (1.2 * 0.40 - _st_out)) < 0.005 and _st_out > 1.2 * _st_avg)
_st_s3 = _st_day(_st_d1, solar_q=40)                 # midday: 4 kWh of sun into the battery
_st_soc3, _ = _st_soc(_st_d1, _st_s3, 5.0)
_st_k3 = {}
_st_r3 = savings.total(savings.day_rows(_st_d1, 96, _st_d1 + 86400, _st_s3, _st_src, _st_buy, _st_sell, None, _st_soc3, _st_k3, (0.95, 0.95)))
_st_p3 = savings.priced(_st_r3, (1.0, 0.0))
check("stock: sun into the battery goes in at the bare sell price - the missed sale and the stock cancel out",
      abs(_st_p3["stock"] - 4 * 3 * 0.05) < 1e-6 and abs(_st_p3["saving"]) < 1e-6)
_st_p1l = savings.priced(_st_r1, (1.21, 0.131))
check("stock: the line incl taxes on the grid part of the stock too - the grid charge day stays about 0",
      abs(_st_p1l["saving"]) < 0.01)
check("stock: without a state of charge nothing changes (no stock)",
      savings.priced(savings.total(savings.day_rows(_st_d0, 96, _st_d0 + 86400, _st_s1, _st_src, _st_buy, _st_sell)), (1.0, 0.0))["stock"] == 0.0)
_st_leg = savings.SavingsData()
_st_leg.restore({"days": {"2026-11-01": [1.0] * 8}})
check("stock: a day stored before 2026.11.8 is kept (no stock) and marked to be worked out again",
      len(_st_leg.days["2026-11-01"]) == 11 and "2026-11-01" in _st_leg.legacy)
_st_now = datetime.fromtimestamp(_st_d0 + 2 * 86400 + 7200, tz=_stz.utc)
async def _st_fetch(ids, start, end):
    out = {k: {} for k in ids}
    for k in ids:
        out[k].update(_st_s1[k]); out[k].update(_st_s2[k])
    return out
async def _st_fetch_soc(start, end):
    return {**_st_soc1, **_st_soc2}
async def _st_prices(start, end):
    return [(start.timestamp(), 0.10)]
_st_data = savings.SavingsData()
_st_data.restore({"days": {(_st_now.date() - timedelta(days=2)).isoformat(): [0.0] * 8}, "prices": {
    (_st_now.date() - timedelta(days=2)).isoformat(): _st_buy, (_st_now.date() - timedelta(days=1)).isoformat(): _st_buy}})
_sa.run(_st_data.async_fill(_st_now, 2, _st_src, _st_fetch, _st_prices, lambda p, ds: p, _st_fetch_soc, (0.95, 0.95)))
_st_days = _st_data.attribute((1.0, 0.0))["days"]
check("stock: the days filled in order, the stock carried from one to the next (and the old day worked out again)",
      len(_st_days) == 2 and abs(_st_days[0][9] - 1.2) < 0.01 and -0.2 < _st_days[1][9] < -0.1
      and _st_data.stock["date"] == (_st_now.date() - timedelta(days=1)).isoformat() and not _st_data.legacy)
_st_att = _st_data.attribute((1.0, 0.0))["stock"]
check("stock: what's in the battery now and its average price, for the card", _st_att["kwh"] > 0 and 0.05 < _st_att["avg"] < 0.2)

# 2026.11.9: a concrete floor gives a heating block's heat off over many hours - the house model looks 36 h back
import math as _fm
_fl_w = [_fm.exp(-j / 12.0) for j in range(36)]
_fl_w = [x / sum(_fl_w) for x in _fl_w]
_fl_t0 = 1_800_000_000 - 1_800_000_000 % 86400
_fl_in, _fl_out, _fl_q = {}, {}, {}
_fl_t = 20.5
for _i in range(24 * 40):
    _h = _fl_t0 + _i * 3600
    _hod = _i % 24
    _fl_out[_h] = 6.0 + 3.0 * _fm.sin(2 * _fm.pi * (_hod - 9) / 24)
    _fl_q[_h] = 1.2 if 2 <= _hod < 6 else 0.0          # a 4-hour block at night
    _fl_in[_h] = round(_fl_t, 3)
    _lag = sum(_fl_w[j] * _fl_q.get(_h - j * 3600, 0.0) for j in range(36))
    _fl_t = _fl_t - 0.004 * (_fl_t - _fl_out[_h]) + 0.08 * _lag
_fl_m = heatpump_house.fit_house(_fl_in, _fl_out, _fl_q)
check("house model: a slow floor (time constant 12 h) is found - up to 2026.11.9 at most 6 h and 12 h back",
      _fl_m is not None and _fl_m["tau"] == 12.0 and _fl_m["r2"] > 0.95)
_fl_d = sorted(_fl_in)[-48]
_fl_day = [(_fl_out[_fl_d + i * 3600], None, None) for i in range(24)]
_fl_hist = [_fl_q[_fl_d - j * 3600] for j in range(35, 0, -1)]
_fl_temps, _ = heatpump_house.simulate(_fl_m, _fl_in[_fl_d], _fl_day, None, _fl_hist, None, fixed_q=[_fl_q[_fl_d + i * 3600] for i in range(24)])
check("house model: a day played again with the measured heat follows the indoor temperature",
      max(abs(_fl_temps[i] - _fl_in[_fl_d + i * 3600]) for i in range(24)) < 0.05)
check("house model: why there's no COP model - the hours that fall out are counted",
      heatpump_house.cop_check({1: 3.5, 2: 0.0, 3: 3.0, 4: 3.2}, {1: 5, 2: 5, 3: 5}, {1: 0.5, 2: 0.5, 3: 0.0}, {1: 2.0})
      == {"hours": 4, "no_outdoor": 1, "no_heating": 1, "out_of_range": 1, "not_whole_hour": 0, "used": 1, "needed": 48})

# 2026.11.10: the heat meter - heating's share of the heat, the COP from the meters, the delay chosen on a whole day
check("heat meter: an hour of only hot water counts 0, only heating whole, a mixed hour by the heating's share of the electricity",
      heatpump_house.heating_heat({1: 3.0, 2: 4.0, 3: 2.0, 4: 1.0}, {1: 0.0, 2: 1.0, 3: 0.5, 4: 0.3}, {1: 1.0, 2: 1.02, 3: 1.0})
      == {1: 0.0, 2: 4.0 * (1.0 / 1.02), 3: 1.0})
check("heat meter: without the total meter every hour with heating counts whole",
      heatpump_house.heating_heat({1: 3.0, 2: 4.0}, {1: 0.0, 2: 1.0}, None) == {1: 0.0, 2: 4.0})
_cm_el = {h: 0.8 for h in range(60)}
_cm_th = {h: 0.8 * (3.0 + 0.1 * (h % 10)) for h in range(60)}
_cm_out = {h: float(h % 10) for h in range(60)}
_cm_m = heatpump_house.fit_cop_meters(_cm_th, _cm_el, _cm_out)
check("heat meter: the COP from the meters per hour, no whole running hours needed (COP 3.0 + 0.1 per degC)",
      _cm_m is not None and abs(_cm_m["c0"] - 3.0) < 1e-6 and abs(_cm_m["c1"] - 0.1) < 1e-6 and _cm_m["n"] == 60)
_fl_m2 = heatpump_house.fit_house(_fl_in, _fl_out, _fl_q)
check("house model: the delay chosen on playing whole heating days again - its error is in the model",
      _fl_m2["day_error_c"] is not None and _fl_m2["day_error_c"] < 0.05 and _fl_m2["tau"] == 12.0)
_fl_th = {h: v * 3.5 for h, v in _fl_q.items()}
_fl_m3 = heatpump_house.fit_house(_fl_in, _fl_out, _fl_q, None, None, None, {"c0": 3.5, "c1": 0.0, "n": 60}, _fl_th)
check("house model: with the measured heat the floor's gain is per kWh of heat (3.5 x smaller than per kWh of electricity)",
      _fl_m3 is not None and abs(_fl_m3["g"] * 3.5 - _fl_m2["g"]) < 1e-3 and _fl_m3["thermal"])

# 2026.11.11: the house's own electricity (ironing, cooking) and one-hour jumps of the room
_gn_in, _gn_g = {}, {}
_gn_t = 20.5
_gn_list = sorted(_fl_out)
for _i, _h in enumerate(_gn_list):
    _hod = _i % 24
    _gn_g[_h] = 2.0 if (_i // 24) % 3 == 0 and 19 <= _hod < 21 else 0.2     # ironing every third evening
    _gn_in[_h] = round(_gn_t, 3)
    _lag = sum(_fl_w[j] * _fl_q.get(_h - j * 3600, 0.0) for j in range(36))
    _gn_t = _gn_t - 0.004 * (_gn_t - _fl_out[_h]) + 0.08 * _lag + 0.15 * _gn_g[_h]
_gn_m = heatpump_house.fit_house(_gn_in, _fl_out, _fl_q, None, None, None, None, None, _gn_g)
_gn_m0 = heatpump_house.fit_house(_gn_in, _fl_out, _fl_q)
check("house model: the house's own electricity as heat - ironing explained (kg ~0.15 degC per kWh), the day played again closely",
      _gn_m is not None and abs(_gn_m["kg"] - 0.15) < 0.01 and _gn_m["day_error_c"] < 0.05
      and (_gn_m0 is None or _gn_m0["day_error_c"] is None or _gn_m0["day_error_c"] > 3 * _gn_m["day_error_c"]))
_sp_in = dict(_fl_in)
for _j, _h in enumerate(sorted(_sp_in)[100::97]):
    _sp_in[_h] += 2.5                         # the room jumps for an hour (an iron next to the sensor)
_sp_m = heatpump_house.fit_house(_sp_in, _fl_out, _fl_q)
check("house model: one-hour jumps of the room are left out of the fit - the floor's gain stays right",
      _sp_m is not None and _sp_m["spikes_left_out"] >= 9 and abs(_sp_m["g"] - _fl_m2["g"]) < 0.01)
check("house model: the room's trend - a one-hour jump doesn't count", heatpump_house.smooth3([20.0, 20.1, 23.0, 20.2, 20.2]) == [20.1, 20.1, 20.2, 20.2, 20.2])
_gp = heatpump_house.gains_profile({_h: (_gn_g[_h]) for _h in _gn_list}, _stz.utc,
                                   datetime.fromtimestamp(_gn_list[-1], tz=_stz.utc).date())
check("house model: the usual own electricity per hour for the forecast", _gp is not None and len(_gp) == 24 and _gp[19] > _gp[3])

# 2026.11.20: the thermostat learned from the house - its switch thresholds from the climate
# entity's history, the house played quarter by quarter with it
thermostat = _load("thermostat")
check("thermostat: only hvac_action counts as its demand",
      thermostat.demand("heat", {"hvac_action": "heating"}) is True and thermostat.demand("heat", {"hvac_action": "idle"}) is False
      and thermostat.demand("heat", {"current_temperature": 19, "temperature": 21}) is None and thermostat.demand("unavailable", {}) is None)
_te = thermostat.switch_events([
    (0, "heat", False, 20.5, 21.0),
    (1000, "heat", True, 20.8, 21.0),       # on at -0.2: clean (no change before)
    (5000, "heat", False, 21.1, 21.0),      # off at +0.1 after 4000 s: clean
    (6000, "heat", False, 21.0, 22.0),      # the setpoint goes up ...
    (6100, "heat", True, 21.0, 22.0),       # ... and it switches on: the change did that
    (9000, "off", False, 21.5, 22.0),       # switched off by hand: the mode
])
check("thermostat: switches found, the ones a setpoint or mode change made aren't clean",
      [e[:2] + e[5:] for e in _te] == [[1000, 1, 1], [5000, 0, 1], [6100, 1, 0], [9000, 0, 0]]
      and _te[0][4] is None and _te[1][4] == 4000 and _te[2][4] == 1100)
check("thermostat: switches merged by moment, old ones go",
      [e[0] for e in thermostat.merge_events([[10, 1, 20, 21, None, 1], [90000 * 70, 0, 21, 21, 5, 1]],
                                             [[90000 * 70, 0, 21.1, 21, 5, 1]], 90000 * 70)] == [90000 * 70])
_tnow = 100 * 86400
_tev = []
for _i in range(30):
    _tev.append([_tnow - _i * 7200, 1, 20.8 + (0.1 if _i % 7 == 0 else 0.0), 21.0, 3000, 1])
    _tev.append([_tnow - _i * 7200 - 3600, 0, 21.1, 21.0, 2000 + _i * 97, 1])
_tl = thermostat.learn(_tev, _tnow)
check("thermostat: on at -0.2 and off at +0.1 learned, a kept minimum pause seen (not the run)",
      _tl["kind"] == "on_off" and _tl["on_c"] == -0.2 and _tl["off_c"] == 0.1 and _tl["mid_c"] == -0.05
      and _tl["min_pause_s"] == 3000 and _tl["min_run_s"] is None)
_tsc = [[_tnow - _i * 3600, _i % 2, 21.0 + _rnd.Random(_i).uniform(-1.0, 1.0), 21.0, 1800, 1] for _i in range(60)]
check("thermostat: scattered switches - a modulating thermostat, too few - still learning",
      thermostat.learn(_tsc, _tnow)["kind"] == "modulating" and thermostat.learn(_tev[:8], _tnow)["kind"] == "learning")
check("thermostat: the demand seconds per hour",
      thermostat.on_seconds([(0, False), (900, True), (2700, False), (4000, None)], 0, 7200) == {0: 1800})
_tpw = thermostat.power({_h * 3600: (2.0 - 0.05 * (_h % 10)) * 0.75 for _h in range(40)},
                        {_h * 3600: 2700 for _h in range(40)}, {_h * 3600: float(_h % 10) for _h in range(40)}, 40 * 3600)
check("thermostat: the heat pump's power per hour of demand, more when colder",
      _tpw is not None and abs(_tpw["b"] + 0.05) < 1e-6 and abs(_tpw["a"] - 2.0) < 1e-6
      and abs(thermostat.power_at(_tpw, 4.0) - 1.8) < 1e-6)


import math as _tmath  # noqa: E402


def _th_house(days=40, seed=5, onc=-0.2, offc=0.1, pw=9.0):
    """A house whose heat pump is switched by an on/off thermostat (played per quarter)."""
    rnd = _rnd.Random(seed)
    w = _hh.kernel(3.0)
    start = int(datetime(2026, 10, 10, tzinfo=_tzA).timestamp())
    ind, out, heat, cop, sp_h, on_h, rows = {}, {}, {}, {}, {}, {}, [(start, "heat", False, 20.3, 19.5)]
    t, hist, on = 20.3, [0.0] * 35, False
    for i in range(days * 24):
        h = start + i * 3600
        lt = datetime.fromtimestamp(h, _tzA)
        tout = 4 + 4 * _tmath.sin(i // 24 * 0.5) + 3 * _tmath.sin((lt.hour - 9) / 24 * 2 * _tmath.pi) + rnd.gauss(0, 0.5)
        sp = 21.0 if 7 <= lt.hour < 22 else 19.5
        prev = sum(w[j] * hist[-j] for j in range(1, 36))
        qsum = tsum = ons = 0.0
        for qi in range(4):
            ts = h + qi * 900
            sens = round(t + rnd.gauss(0, 0.02), 1)
            if qi == 0 and lt.hour in (7, 22):
                rows.append((ts - 60, "heat", on, sens, sp))
            rows.append((ts, "heat", on, sens, sp))
            if on and sens >= sp + offc:
                on = False
                rows.append((ts + 1, "heat", False, sens, sp))
            elif not on and sens <= sp + onc:
                on = True
                rows.append((ts + 1, "heat", True, sens, sp))
            qq = pw * (1 + 0.03 * (5 - tout) / 5) if on else 0.0
            d = t - tout
            t += (0.03 - 0.02 * d + 0.12 * (w[0] * qq + prev)) / 4 + rnd.gauss(0, 0.005)
            qsum += qq
            tsum += t
            ons += 900 if on else 0
        c = 3.5 + 0.08 * tout
        ind[h], out[h], heat[h], cop[h] = round(tsum / 4, 2), round(tout, 2), round(qsum / 4 / c, 3), round(c, 2)
        sp_h[h], on_h[h] = sp, int(ons)
        hist = (hist + [qsum / 4])[-35:]
    return ind, out, heat, cop, sp_h, on_h, rows


_ti, _to, _tq, _tc, _tsp, _ton, _trows = _th_house()
_tlearned = thermostat.learn(thermostat.switch_events(_trows), max(_ti))
_tday = datetime.fromtimestamp(max(_ti), _tzA).date()
_tprof = [19.5] * 7 + [21.0] * 15 + [19.5] * 2
_tr0 = _hh.learn(_ti, _to, _tq, None, None, None, _tc, _tzA, _tday, _tprof, [1 / 24] * 24)
_tr1 = _hh.learn(_ti, _to, _tq, None, None, None, _tc, _tzA, _tday, _tprof, [1 / 24] * 24,
                 thermo=_tlearned, on_s=_ton, setpoint=_tsp)
check("thermostat house: its thresholds learned from the switches",
      _tlearned["kind"] == "on_off" and _tlearned["on_c"] == -0.2 and _tlearned["off_c"] == 0.1)
check("thermostat house: played per quarter with the thermostat the hours land clearly better - used",
      _tr1["review"]["thermostat"]["used"] and _tr1["review"]["hour_error_kwh"] < 0.6 * _tr0["review"]["hour_error_kwh"]
      and _tr1["review"]["thermostat"]["controller_hour_error_kwh"] == _tr0["review"]["hour_error_kwh"]
      and (_tr1["model"].get("thermostat") or {}).get("on_c") == -0.2 and _tr0["model"].get("thermostat") is None
      and _tr1["thermostat"]["power_el"]["b"] < 0)
_tsim_t, _tsim_q = _hh.simulate(_tr1["model"], 20.8, [(3.0, None, None)] * 24, [21.0 - 0.05] * 24, [0.0] * 35, _tr1["cop"])
check("thermostat house: the forecast heats in blocks (on/off), the room in the band",
      sum(1 for q in _tsim_q if q < 0.01) >= 3 and max(_tsim_q) > 1.5 * (sum(_tsim_q) / len(_tsim_q))
      and all(20.4 < x < 21.6 for x in _tsim_t[3:]))
# a thermostat that places the hours worse (thresholds that don't fit the house) is not used
_tbad = {**_tlearned, "on_c": -1.5, "off_c": 1.5, "mid_c": 0.0}
_tr2 = _hh.learn(_ti, _to, _tq, None, None, None, _tc, _tzA, _tday, _tprof, [1 / 24] * 24,
                 thermo=_tbad, on_s=_ton, setpoint=_tsp)
check("thermostat house: a thermostat that places the hours worse stays out of the model",
      not _tr2["review"]["thermostat"]["used"] and _tr2["model"].get("thermostat") is None
      and _tr2["review"]["hour_error_kwh"] == _tr0["review"]["hour_error_kwh"])

# 2026.11.21: a myenergi zappi - its status as the Victron's, its charge mode per plan, the plan at Fast without sun
check("zappi: plug / charge status as the session's Status values",
      evc.zappi_status("EV Disconnected", "Paused") == "disconnected" and evc.zappi_status("EV Connected", "Completed") == "charged"
      and evc.zappi_status("Charging", "Charging") == "charging" and evc.zappi_status("EV Connected", "Paused") == "connected"
      and evc.zappi_status("unavailable", "unavailable") is None)
_zt = lambda mode, charge, cur, why="x": {"mode": mode, "charge": charge, "current": cur, "why": why}
check("zappi: the charge mode per target - off Stopped, min current Eco, more Fast, the sun (also full-by between windows) Stopped (2026.11.31)",
      evc.zappi_mode(_zt("manual", False, None), "asap", 6) == "Stopped"
      and evc.zappi_mode(_zt("manual", True, 6), "calm", 6) == "Eco"
      and evc.zappi_mode(_zt("manual", True, 13), "asap", 6) == "Fast"
      and evc.zappi_mode(_zt("auto", True, None), "solar", 6) == "Stopped"
      and evc.zappi_mode(_zt("auto", True, None), "deadline", 6) == "Stopped"
      and evc.zappi_mode(None, "asap", 6) is None)
_zrt = ev_runtime.EvRuntime()
_zrt.ctx = {"charger": "zappi"}
_vrt_v = ev_runtime.EvRuntime()
_vrt_v.ctx = {"charger": "victron"}
check("zappi: a full-by plan's windows only at the max current (Fast), no sun in between (Stopped, 2026.11.31); the Victron keeps its range",
      _zrt._plan_range(6, 13) == (13, 13, False, 6) and _vrt_v._plan_range(6, 13) == (6, 13, True, 6))
# 2 kW of surplus all morning: Eco+ (from 1.4 kW on) takes it - planned with the zappi's own threshold, not Fast's 3 kW
_zsun = [2.0] * 6 + [0.0] * 42
_zfb_eco = evc.plan_full_by(0, 8 * 3600, 6.0, _zsun, 0, [0.3] * 96, 0, 1, 13, 13, margin=0, sun_min_a=6)
_zfb_fast = evc.plan_full_by(0, 8 * 3600, 6.0, _zsun, 0, [0.3] * 96, 0, 1, 13, 13, margin=0)
check("zappi: full by counts the sun from about 1.4 kW of surplus (Eco+), the windows still at Fast",
      _zfb_eco["solar_kwh"] > 5.9 and _zfb_fast["solar_kwh"] == 0.0 and _zfb_eco["current_a"] == 13)
_zn = [5.0] * 48
_zplan_sun = evc.plan_deadline(0, 6 * 3600, 3.0, _zn, 0, [0.3] * 96, 0, 1.4, 3.0)
_zplan_nosun = evc.plan_deadline(0, 6 * 3600, 3.0, _zn, 0, [0.3] * 96, 0, 1.4, 3.0, sun=False)
check("full by: without sun the plan buys it all in grid quarters", _zplan_sun["solar_kwh"] > 2.9 and _zplan_nosun["solar_kwh"] == 0.0
      and _zplan_nosun["grid_kwh"] == 3.0)

# 2026.11.22: the night limit on the battery - a night charge puts exactly the night speed into the battery
# (the house from the grid on top), and at night the battery gives the house at most the night speed
_nb_now = datetime(2026, 11, 9, 23, 0, tzinfo=ZoneInfo("Europe/Amsterdam"))
_nb_net = [-0.8] * 48                                        # the house takes 0.8 kW all night
_nb_grid = forecasting.grid_charge_rates(_nb_net, _nb_now, 5.5, 5.0, 192, 1.0, 1.0, night_kw=1.5)
_nb_batt = forecasting.grid_charge_rates(_nb_net, _nb_now, 5.5, 5.0, 192, 1.0, 1.0, night_kw=1.5, night_battery=True)
_nb_u = 92                                                   # 23:00
check("night limit on the battery: a night charge adds the night speed plus the house it no longer feeds (1.5 + 0.8 kW)",
      abs(_nb_batt[_nb_u] - (1.5 + 0.8) / 4) < 1e-6 and abs(_nb_grid[_nb_u] - 1.5 / 4) < 1e-6)
_nb_bf = forecasting.build_battery_forecast([-3.0] * 12, 20.0, _nb_now, night_max_discharge_kw=1.5)
_nb_bf0 = forecasting.build_battery_forecast([-3.0] * 12, 20.0, _nb_now)
check("night limit on the battery: at night the battery gives at most 1.5 kW (an oven of 3 kW: the rest from the grid), by day all",
      abs((_nb_bf[1] - _nb_bf[2]) - 1.5) < 0.01 and abs((_nb_bf0[1] - _nb_bf0[2]) - 3.0) < 0.01
      and abs((_nb_bf[8] - _nb_bf[9]) - 3.0) < 0.01)            # 07:00 onwards: day again

# 2026.11.22: an EV battery quarter at night - the battery gives at most the night limit (minus the house),
# so a car of 3.7 kW doesn't fit a battery quarter at night (it gets grid quarters at their real price)
_eb_tz = ZoneInfo("Europe/Amsterdam")
_eb_h0 = int(datetime(2026, 11, 9, 21, 0, tzinfo=_eb_tz).timestamp())
_eb = evc.battery_option(_eb_h0, _eb_h0, [-0.4] * 12, _eb_h0 + 12 * 3600, 20.0, 5.0, 30.0, 6.0, 0.9, 1.5, _eb_tz)
_eb0 = evc.battery_option(_eb_h0, _eb_h0, [-0.4] * 12, _eb_h0 + 12 * 3600, 20.0, 5.0, 30.0, 6.0, 0.9)
check("EV battery quarters: at night the room is the night limit minus the house (1.1 kW), by day the battery's max (5.6 kW)",
      abs(_eb["room_kw"][0] - 5.6) < 1e-6 and abs(_eb["room_kw"][1] - 1.1) < 1e-6 and abs(_eb["room_kw"][10] - 5.6) < 1e-6
      and abs(_eb0["room_kw"][1] - 5.6) < 1e-6)

# 2026.11.25: what a night quarter costs with the night limit on the battery - the grid only gives what the
# battery (1.5 kW) and the house take, nothing goes back; before, the full charge speed (5.5 kW) counted as
# bought and the rest as sent back, which with the buy price incl. tax and the sell price without made a
# night quarter (live: 0.40 incl) look dearer than a full-speed evening quarter (0.49 incl) - installation C
_nc_now = datetime(2026, 11, 9, 21, 0, tzinfo=ZoneInfo("Europe/Amsterdam"))
_nc_net = [-0.35] * 48
_nc_rates = forecasting.grid_charge_rates(_nc_net, _nc_now, 5.5, 5.5, 192, 0.9, 0.95, night_kw=1.5, night_battery=True)
_nc_imp = forecasting.grid_charge_imports(_nc_rates, _nc_now, 5.5, 0.9, night_kw=1.5, night_battery=True)
_nc_imp_grid = forecasting.grid_charge_imports(_nc_rates, _nc_now, 5.5, 0.9, night_kw=1.5)
_nc_sell = [0.30] * 88 + [0.226] * 104                      # 21:00-22:00 0.30, the night 0.226 (bare)
_nc_buy = [round(1.2096 * p + 0.131, 5) for p in _nc_sell]  # incl. tax
check("charge imports: by day the charge speed, at night with the limit on the battery what the battery and house take,"
      " with the limit on the grid setpoint the night speed",
      abs(_nc_imp[85] - 5.5 / 4) < 1e-6 and abs(_nc_imp[100] - _nc_rates[100] / 0.9) < 1e-4
      and abs(_nc_imp_grid[100] - 1.5 / 4) < 1e-6)


def _nc_plan(imports):
    return plans._schedule_charge([(120, 3.0, True)], _nc_rates, _nc_buy, _nc_sell, 84, 192, imports, 0.9, 3,
                                  [], 84, 30.0)


_nc_old = _nc_plan(5.5 / 4)
_nc_new = _nc_plan(_nc_imp)
check(f"night limit on the battery: a charge goes slowly into the cheaper night ({_nc_new[:2]}...), not into the"
      f" dearer evening at full speed as before ({_nc_old})",
      _nc_old and max(_nc_old) < 88 and _nc_new and min(_nc_new) >= 88)

# 2026.11.26: the rest of a running window isn't a lone quarter - up to 2026.11.25 its last quarter took one
# more every quarter, so a battery window planned 17:00-18:15 ran on to 20:00 and the cheaper night quarters
# went (installation C, 9 Nov). Replayed minute by minute with the car charging in its windows.
_lq_tz = ZoneInfo("Europe/Amsterdam")
_lq_ps = int(datetime(2026, 11, 9, 0, 0, tzinfo=_lq_tz).timestamp())
_lq_prices = [0.40] * 68 + [0.66] * 24 + [0.41] * 8 + [0.47] * 4 + [0.42] * 88   # incl: 17:00-23:00 dear, 23-01 cheap
_lq_prices[-1] = 0.38                                       # refill: 0.38 / 0.855 = 0.444 per kWh from the battery
_lq_net = [-1.2] * 3 + [-0.25] * 47
_lq_h0 = int(datetime(2026, 11, 9, 17, 0, tzinfo=_lq_tz).timestamp())
_lq_dl = int(datetime(2026, 11, 10, 2, 0, tzinfo=_lq_tz).timestamp())
_lq_t, _lq_left, _lq_bw, _lq_level = _lq_h0 + 420, 9.0, [], 25.5
_lq_batt_end = None
while _lq_t < _lq_h0 + 3 * 3600:
    _q = _lq_t - _lq_t % 900
    _kb = next((list(range(_q, b, 900)) for a, b in _lq_bw if a <= _lq_t < b), [])
    _b = evc.battery_option(_lq_t, _lq_h0, _lq_net, _lq_dl, _lq_level, 10.5, 30.0, 6.0, 0.855, 2.0, _lq_tz)
    _p = evc.plan_full_by(_lq_t, _lq_dl, _lq_left, _lq_net, _lq_h0, _lq_prices, _lq_ps, 1, 13, 13,
                          keep_battery=_kb, battery=_b, sun=False, sun_min_a=6)
    _lq_bw = _p["battery_windows"]
    if evc.in_windows(_lq_t, _lq_bw) or evc.in_windows(_lq_t, _p["windows"]):
        _lq_left -= 2.95 / 60
        _lq_level -= 2.95 / 60 / 0.95
    elif _lq_batt_end is None:
        _lq_batt_end = _lq_t
    _lq_t += 60
check(f"a running battery window ends where it was planned (about 18:15), it doesn't grow quarter by quarter"
      f" ({datetime.fromtimestamp(_lq_batt_end, _lq_tz):%H:%M}, {_lq_left:.2f} kWh left for the night)" if _lq_batt_end
      else "a running battery window ends where it was planned - it ran on to 20:00",
      _lq_batt_end is not None and _lq_batt_end <= _lq_h0 + 2 * 3600 and _lq_left > 4.0)

# 2026.11.29: every recorded update of a thermostat (2026.11.27) - several in the same second, one with an
# unknown value: sorting the (time, value) pairs compared None with a number (live: "'<' not supported between
# instances of 'float' and 'NoneType'", the whole read failed)
_dup_t0 = 1794200400
_dup = [(_dup_t0, 21.0), (_dup_t0 + 600, None), (_dup_t0 + 600, 20.5), (_dup_t0 + 1800, 20.5)]
_dup_b = [(_dup_t0, True), (_dup_t0 + 600, None), (_dup_t0 + 600, False), (_dup_t0 + 1800, False)]
try:
    _dup_ok = (heatpump.step_hourly_means(_dup, _dup_t0, _dup_t0 + 3600) is not None
               and heatpump.demand_hours(_dup_b, _dup_t0, _dup_t0 + 3600, ZoneInfo("Europe/Amsterdam")) is not None
               and thermostat.on_seconds(_dup_b, _dup_t0, _dup_t0 + 3600) is not None)
except TypeError as _e:
    _dup_ok = False
check("thermostat history: updates in the same second, one unknown, don't break the read", _dup_ok)

# 2026.11.30: a quarter that started with the house from the grid is finished that way - with the battery
# nearly full and the sun filling it to the top later on, the minute-by-minute plan flipped (installation A,
# 10 Nov 05:21-05:29: house from grid / standby every minute or two)
_kq_prev = {"active": True, "start_unit": 86, "end_unit": 89, "grid_units": [20, 21, 22], "grid_unit_kwh": [0.28, 0.28, 0.28],
            "grid_kwh": 0.84}
_kq_new = {"active": True, "start_unit": 86, "end_unit": 89}                      # this minute's plan: no hold fits
_kq = plans.keep_grid_use_quarter(_kq_prev, _kq_new, 21)
_kq_next = plans.keep_grid_use_quarter(_kq, {"active": True, "start_unit": 86, "end_unit": 89}, 21)
_kq_later = plans.keep_grid_use_quarter(_kq, {"active": True, "start_unit": 86, "end_unit": 89}, 23)
_kq_charge = plans.keep_grid_use_quarter(_kq_prev, {"active": True, "start_unit": 21, "end_unit": 24}, 21)
check("house from the grid: a started quarter stays (also the minute after), the next one is decided afresh,"
      " a charge in that quarter wins",
      plans.grid_use_now(_kq, 21) and _kq["grid_unit_kwh"] == [0.28] and plans.grid_use_now(_kq_next, 21)
      and not plans.grid_use_now(_kq_later, 23) and not plans.grid_use_now(_kq_charge, 21))

# 2026.11.31: the zappi's Grid CT sits between the Victron and the grid - Eco/Eco+ chase the house battery up
# to the max; so Eco or Fast only in a planned or chosen charge, Stopped otherwise (live C, 10 Nov 18:58)
check("zappi: outside a full-by window Stopped, in a grid or battery window Fast",
      evc.zappi_mode(evc.charger_target({"choice": "deadline", "need_kwh": 5.0, "windows": [[1000, 2000]], "plan": {"current_a": 13}},
                                        500, 6, 13), "deadline", 6, 13) == "Stopped"
      and evc.zappi_mode(evc.charger_target({"choice": "deadline", "need_kwh": 5.0, "windows": [[1000, 2000]], "plan": {"current_a": 13}},
                                            1500, 6, 13), "deadline", 6, 13) == "Fast"
      and evc.zappi_mode(evc.charger_target({"choice": "deadline", "need_kwh": 5.0, "windows": [], "battery_windows": [[1000, 2000]],
                                             "plan": {"current_a": 13}}, 1500, 6, 13), "deadline", 6, 13) == "Fast")
check("zappi: min current equal to the max (both 13 A) - calm, fast and a window all Fast; min below the max keeps calm on Eco",
      evc.zappi_mode(_zt("manual", True, 13), "calm", 13, 13) == "Fast"
      and evc.zappi_mode(_zt("manual", True, 13), "asap", 13, 13) == "Fast"
      and evc.zappi_mode(evc.charger_target({"choice": "calm"}, 0, 13, 13), "calm", 13, 13) == "Fast"
      and evc.zappi_mode(_zt("manual", True, 6), "calm", 6, 13) == "Eco")
_zfb_ns = evc.plan_full_by(0, 8 * 3600, 6.0, _zsun, 0, [0.3] * 96, 0, 1, 13, 13, margin=0, sun=False, sun_min_a=6)
check("zappi: a full-by plan without the sun buys it all in windows, even with surplus forecast",
      _zfb_ns["solar_kwh"] == 0.0 and abs(_zfb_ns["grid_kwh"] - 6.0) < 1e-6 and _zfb_ns["windows"])

# 2026.11.32: the spike plan's cheapest buy price only counts from now on - a past low (A, 11 Nov 03:45, 0.364 incl)
# made a spike at 10:45 against the 17:45 peak (0.453 bare) and the charge bought 11.5 kWh at ~0.56 incl
_a11_sell = [0.232, 0.216, 0.206, 0.204, 0.213, 0.208, 0.209, 0.204, 0.204, 0.2, 0.201, 0.197, 0.2, 0.197, 0.197, 0.193, 0.199, 0.198, 0.199, 0.202, 0.202, 0.198, 0.207, 0.215, 0.206, 0.234, 0.255, 0.284, 0.263, 0.285, 0.3, 0.303, 0.338, 0.345, 0.349, 0.345, 0.368, 0.353, 0.355, 0.345, 0.379, 0.362, 0.347, 0.342, 0.365, 0.356, 0.362, 0.354, 0.36, 0.354, 0.369, 0.369, 0.392, 0.361, 0.36, 0.362, 0.347, 0.362, 0.388, 0.381, 0.38, 0.372, 0.38, 0.37, 0.385, 0.401, 0.409, 0.422, 0.422, 0.444, 0.45, 0.453, 0.435, 0.439, 0.419, 0.421, 0.396, 0.394, 0.383, 0.388, 0.384, 0.353, 0.337, 0.324, 0.329, 0.303, 0.278, 0.261, 0.272, 0.255, 0.245, 0.228, 0.235, 0.217, 0.209, 0.2]
_a11_buy = [0.41156, 0.3922, 0.3801, 0.37768, 0.38857, 0.38252, 0.38373, 0.37768, 0.37768, 0.37284, 0.37405, 0.36921, 0.37284, 0.36921, 0.36921, 0.36437, 0.37163, 0.37042, 0.37163, 0.37526, 0.37526, 0.37042, 0.38131, 0.39099, 0.3801, 0.41398, 0.4394, 0.47449, 0.44908, 0.4757, 0.49385, 0.49748, 0.53983, 0.5483, 0.55314, 0.5483, 0.57613, 0.55798, 0.5604, 0.5483, 0.58944, 0.56887, 0.55072, 0.54467, 0.5725, 0.56161, 0.56887, 0.55919, 0.56645, 0.55919, 0.57734, 0.57734, 0.60517, 0.56766, 0.56645, 0.56887, 0.55072, 0.56887, 0.60033, 0.59186, 0.59065, 0.58097, 0.59065, 0.57855, 0.5967, 0.61606, 0.62574, 0.64147, 0.64147, 0.66809, 0.67535, 0.67898, 0.6572, 0.66204, 0.63784, 0.64026, 0.61001, 0.60759, 0.59428, 0.60033, 0.59549, 0.55798, 0.53862, 0.52289, 0.52894, 0.49748, 0.46723, 0.44666, 0.45997, 0.4394, 0.42729, 0.40672, 0.41519, 0.39341, 0.38373, 0.37284]
_a11 = dict(all_price=_a11_sell, buy_price=_a11_buy, battery_forecast=[21.6] * 72, usage=[1.0] * 121,
            low_threshold_kwh=9.0, upper_limit_kwh=30.0, high_threshold_kwh=31.5, spike_margin=0.045, charge_speed_kw=7.0,
            spike_discharge_speed_kw=15.0, neg_plan={"active": False}, minimum_charge_target_kwh=2.0,
            charge_efficiency=0.95, discharge_efficiency=0.95, today_units=96)
check("spike plan: a cheap quarter already past (03:45) no longer makes a spike at 10:45 (A, 11 Nov, margin 0.045)",
      plans.compute_spike_plan(None, cur_unit=43, **_a11)["active"] is False)
_a11_night = plans.compute_spike_plan(None, cur_unit=0, **_a11)
check("spike plan: at midnight the same day still plans it - charge around 03:45, sale on the 17:45 peak",
      _a11_night["active"] and _a11_night["low_price_unit"] == 15 and _a11_night["high_price_unit"] == 71
      and _a11_night["charge_start_unit"] < 20)
_a11_prev = dict(_a11_night, charge_start_unit=12, charge_end_unit=20)
_a11_top = plans.compute_spike_plan(_a11_prev, cur_unit=43, **_a11)
check("spike plan: once its charge has run, the past low still counts - the sale stays, a top-up only below the cap",
      _a11_top["active"] and _a11_top["topup"] and _a11_top["high_price_unit"] == 71
      and _a11_top["charge_start_unit"] == _a11_top["charge_end_unit"])

# --- 2026.11.33: the return setpoint down in steps while the compressor runs (A, 11 Nov: 27.5 -> 26.5
# with the return at 27.4 - runs of 13-29 min instead of modulating down)
check("floor: running, return near the setpoint - one step down (27.5 -> 27.0), not straight to 26.5",
      fcm.step_down(26.5, 27.5, 27.4, True, 0.5) == 27.0)
check("floor: running, return still above setpoint + 0.1 - the setpoint stays (27.0 with the return at 27.3)",
      fcm.step_down(26.5, 27.0, 27.3, True, 0.5) == 27.0)
check("floor: running, return within 0.1 of the setpoint - the next step, never below the new value",
      fcm.step_down(26.5, 27.0, 27.1, True, 0.5) == 26.5 and fcm.step_down(26.8, 27.5, 27.5, True, 0.5) == 27.0
      and fcm.step_down(26.8, 27.0, 27.0, True, 0.5) == 26.8)
check("floor: compressor off - straight to the new value",
      fcm.step_down(26.5, 27.5, 27.4, False, 0.5) == 26.5)
check("floor: up - straight away, also while running",
      fcm.step_down(28.0, 27.0, 27.4, True, 0.5) == 28.0)
check("floor: a cold start (the return already at the new value) - straight to it",
      fcm.step_down(26.5, 28.0, 25.0, True, 0.5) == 26.5 and fcm.step_down(26.5, 28.0, 26.6, True, 0.5) == 26.5)
check("floor: without a return temperature or current setpoint - the new value as it was",
      fcm.step_down(26.5, 27.5, None, True, 0.5) == 26.5 and fcm.step_down(26.5, None, 27.4, True, 0.5) == 26.5)
check("floor: compressor running from the Qube's status (heating, starting up), not on hot water; else the heat",
      fcm.compressor_running("heating", "ch", 0.0) and fcm.compressor_running("compressor_startup", None, None)
      and not fcm.compressor_running("heating", "dhw", 4.0) and not fcm.compressor_running("standby", "ch", 4.0)
      and not fcm.compressor_running("heating_dhw", "dhw", 4.0)
      and fcm.compressor_running(None, None, 3.7) and not fcm.compressor_running(None, None, 0.0))

# --- 2026.11.33: the floor due by 09:00, only the morning peak before it (0.436 / 0.429 incl),
# the cheap hours (0.363 / 0.327) after it: the house from the grid until then, not a charge in the peak
_cs_buy = [0.436, 0.429, 0.445, 0.430, 0.363, 0.327]
_cs_holds: list = []
_cs = plans._schedule_charge([(2, 0.4, True)], [0.36] * 6, _cs_buy, _cs_buy, 0, 6, 0.425, 0.9, 2, [], 0, 100.0,
                             hold_rates=[0.25] * 6, hold_factor=0.95, holds_out=_cs_holds)
check("floor before the cheap hours: the house from the grid in the peak, no charge there "
      "(the cheap quarters 4-5 from the grid as always)",
      _cs == [] and _cs_holds == [0, 1, 4, 5])
_cs_more: list = []
_cs2 = plans._schedule_charge([(2, 0.4, True), (6, 1.4, True)], [0.36] * 6, _cs_buy, _cs_buy, 0, 6, 0.425, 0.9, 2, [], 0,
                              100.0, hold_rates=[0.25] * 6, hold_factor=0.95, holds_out=_cs_more)
check("... 1.4 kWh by the end: all from the grid (0.445 x 0.95 beats upgrading a cheap held quarter to a charge)",
      _cs2 == [] and _cs_more == [0, 1, 2, 3, 4, 5])
_cs_soft: list = []
plans._schedule_charge([(2, 0.4, False)], [0.36] * 6, _cs_buy, _cs_buy, 0, 6, 0.425, 0.9, 2, [], 0, 100.0,
                       hold_rates=[0.25] * 6, hold_factor=0.95, holds_out=_cs_soft)
check("... a soft part still only takes the house from the grid below the lowest price after the losses",
      _cs_soft == [4, 5])

# --- 2026.11.33: the short-term usage correction (e.g. 0.92 kWh/h measured at night against ~0.35 forecast)
usage_forecast_mod = _load("usage_forecast")
_uf = usage_forecast_mod
check("short-term: the difference per hour over the last three hours (+0.57 kWh/h)",
      _uf.short_term_offset([0.92, 0.91, 0.93], [0.35, 0.34, 0.36]) == 0.57)
check("short-term: less used than forecast counts too (-0.2 kWh/h)",
      _uf.short_term_offset([0.2, 0.2, 0.2], [0.4, 0.4, 0.4]) == -0.2)
check("short-term: under 0.3 kWh off over the three hours together - no correction",
      _uf.short_term_offset([0.45, 0.45, 0.45], [0.36, 0.36, 0.36]) == 0.0)
check("short-term: an hour missing (measured or forecast) - no correction",
      _uf.short_term_offset([0.9, None, 0.9], [0.3, 0.3, 0.3]) is None
      and _uf.short_term_offset([0.9, 0.9, 0.9], [0.3, None, 0.3]) is None
      and _uf.short_term_offset([0.9, 0.9], [0.3, 0.3]) is None)
_st_u, _st_add = _uf.apply_short_term([0.35] * 8, 0.6)
check("short-term: added in full this hour, fading out over six hours, nothing from the 6th on",
      _st_add == [0.6, 0.5, 0.4, 0.3, 0.2, 0.1, 0.0, 0.0] and _st_u[0] == 0.95 and _st_u[6] == 0.35)
_st_d, _st_dadd = _uf.apply_short_term([0.1, 0.5], -0.3)
check(f"short-term: a correction down never below 75 W ({_st_d})", _st_d == [0.075, 0.25] and _st_dadd == [-0.025, -0.25])
check("short-term: an hour already below 75 W isn't raised by a correction down",
      _uf.apply_short_term([0.05, 0.4], -0.3)[0] == [0.05, 0.15])
check("short-term: no offset - the forecast as it was", _uf.apply_short_term([0.3, 0.4], 0.0) == ([0.3, 0.4], [0.0, 0.0])
      and _uf.apply_short_term([0.3], None) == ([0.3], [0.0]))
_hh_sums = {"imp": {0: 10.0, 3600: 11.0}, "exp": {0: 5.0, 3600: 5.2}, "car": {0: 1.0, 3600: 1.5}}
check("short-term: an hour's usage like the forecast counts it - the identity minus the car / heat pump",
      _uf.household_hour(_hh_sums, (["imp"], ["exp"], [], None, None), ["car"], 3600) == 0.3
      and _uf.household_hour(_hh_sums, (["imp"], [], [], None, None), None, 3600) == 1.0
      and _uf.household_hour(_hh_sums, (["imp"], ["missing"], [], None, None), None, 3600) is None)

# --- 2026.11.34: what a charge quarter really imports - the grid can't give more than the house and the battery take
# (a setpoint above the battery's maximum is on purpose: full speed without sun, the house covered on top); nothing
# is sold back. Up to then 10 kW counted as bought against a 5.5 kW battery and the rest as sold at the bare price,
# so the sunniest (cheapest) quarters ranked behind dearer ones.
_gi_now = datetime(2026, 11, 12, 11, 0, tzinfo=ZoneInfo("Europe/Amsterdam"))
_gi_net = [-1.0, 2.0, 7.0]
_gi_rates = forecasting.grid_charge_rates(_gi_net, _gi_now, 10.0, 5.5, 96, 0.9, 0.95, house_efficiency=(1.0, 1.0))
_gi = forecasting.grid_charge_imports(_gi_rates, _gi_now, 10.0, 0.9, net=_gi_net, max_charge_kw=5.5,
                                      house_efficiency=(1.0, 1.0))
check("charge imports: no sun - the house (1 kW) and the battery's maximum (5.5 / 0.9), not the 10 kW setpoint",
      abs(_gi[44] - (1.0 + 5.5 / 0.9) / 4) < 1e-3)
check("charge imports: 2 kW sun into the battery - the grid only the rest up to its maximum ((5.5 - 2) / 0.9)",
      abs(_gi[48] - (3.5 / 0.9) / 4) < 1e-3 and abs(_gi[48] - _gi_rates[48] / 0.9) < 1e-3)
check("charge imports: the sun alone above the battery's maximum - nothing from the grid", _gi[52] == 0.0)
_gi_low = forecasting.grid_charge_imports(_gi_rates, _gi_now, 3.0, 0.9, net=_gi_net, max_charge_kw=5.5,
                                          house_efficiency=(1.0, 1.0))
check("charge imports: a setpoint below what they take - the setpoint", abs(_gi_low[44] - 3.0 / 4) < 1e-6)
_gi_buy = [0.36] * 48 + [0.33] * 4 + [0.36] * 44     # a cheap sunny hour (12:00) between dearer ones
_gi_sell = [0.19] * 48 + [0.16] * 4 + [0.19] * 44
_gi_net2 = [-1.0, 1.5, -1.0]
_gi_rates2 = forecasting.grid_charge_rates(_gi_net2, _gi_now, 10.0, 5.5, 96, 0.9, 0.95, house_efficiency=(1.0, 1.0))
_gi_imp2 = forecasting.grid_charge_imports(_gi_rates2, _gi_now, 10.0, 0.9, net=_gi_net2, max_charge_kw=5.5,
                                           house_efficiency=(1.0, 1.0))
_gi_pick = plans._schedule_charge([(56, 3.0, True)], _gi_rates2, _gi_buy, _gi_sell, 44, 56, _gi_imp2, 0.9, 2, [], 44, 100.0)
_gi_old = plans._schedule_charge([(56, 3.0, True)], _gi_rates2, _gi_buy, _gi_sell, 44, 56, 2.5, 0.9, 2, [], 44, 100.0)
check("charge imports: the cheap sunny hour is chosen (before: the dearer hours around it looked cheaper)",
      _gi_pick[:2] == [48, 49] and all(u < 48 or u >= 52 for u in _gi_old))

# 2026.11.35: the house model's self-check in blocks of 6 hours, each started from the
# measured room - and floor control "full": the hours ESS Manager switched the heat demand
# played as it plans them (smooth controller), so the model stays in "full"
# (2026.11.70) the old self-check is played with the switching it was made for
_fz_start_runs = floor_control.START_DEBT_RUNS
floor_control.START_DEBT_RUNS = 0.5
_fz_w = _hh.kernel(3.0)
_fz_rnd = _rnd.Random(5)
_fz_noise = _rnd.Random(11)
_fz_start = int(datetime(2026, 10, 10, tzinfo=_tzA).timestamp())
_fz_days_th, _fz_days_ess = 40, 10
_fz_n = (_fz_days_th + _fz_days_ess) * 24
_fz_tout = [4 + 4 * _tmath.sin(i // 24 * 0.5) + 3 * _tmath.sin((datetime.fromtimestamp(_fz_start + i * 3600, _tzA).hour - 9) / 24 * 2 * _tmath.pi)
            + _fz_rnd.gauss(0, 0.5) for i in range(_fz_n + 48)]
_fz_sp = [21.0 if 7 <= datetime.fromtimestamp(_fz_start + i * 3600, _tzA).hour < 22 else 19.5 for i in range(_fz_n + 48)]
_fz = {"ind": {}, "out": {}, "heat": {}, "cop": {}, "sp": {}, "on": {}, "ess": {}, "rows": [(_fz_start, "heat", False, 20.3, 19.5)]}
_fz_prof = [19.5] * 7 + [21.0] * 15 + [19.5] * 2


def _fz_shape(end):
    tot = [0.0] * 24
    for h, v in _fz["heat"].items():
        if end - 28 * 86400 <= h < end:
            tot[datetime.fromtimestamp(h, _tzA).hour] += v
    return [x / (sum(tot) or 1.0) for x in tot]


def _fz_run(first_day, n_days, plan_model=None, state=None):
    """The synthetic thermostat house on: the thermostat switches, or (plan_model) ESS
    Manager plans each hour with the smooth controller and switches via control_step -
    the thermostat's helper still switching at its own thresholds."""
    t, hist, th_on, ctl = state["t"], state["hist"], state["th_on"], state["ctl"]
    for i in range(first_day * 24, (first_day + n_days) * 24):
        h = _fz_start + i * 3600
        tout, sp = _fz_tout[i], _fz_sp[i]
        prev = sum(_fz_w[j] * hist[-j] for j in range(1, 36))
        c = 3.5 + 0.08 * tout
        plan = None
        if plan_model is not None:
            _qh = [_fz["heat"][_fz_start + (i - k) * 3600] for k in range(35, 0, -1)]
            _, _q = _hh.simulate(plan_model, t, [(_fz_tout[i + k], None, None) for k in range(24)], _fz_sp[i:i + 24], _qh, None)
            plan = (_q[0] if _q else 0.0) * c
        qsum = tsum = ons = ess = 0.0
        for qi in range(4):
            ts = h + qi * 900
            sens = round(t + _fz_noise.gauss(0, 0.02), 1)
            if qi == 0 and datetime.fromtimestamp(h, _tzA).hour in (7, 22):
                _fz["rows"].append((ts - 60, "heat", th_on, sens, sp))
            _fz["rows"].append((ts, "heat", th_on, sens, sp))
            if th_on and sens >= sp + 0.1:
                th_on = False
                _fz["rows"].append((ts + 1, "heat", False, sens, sp))
            elif not th_on and sens <= sp - 0.2:
                th_on = True
                _fz["rows"].append((ts + 1, "heat", True, sens, sp))
            p_full = 9.0 * (1 + 0.03 * (5 - tout) / 5)
            if plan is not None:
                pump = False
                for sub in range(3):
                    pump = floor_control.control_step(ctl, ts + sub * 300, plan, p_full if ctl["on"] else 0.0, sens, sp, p_full, p_full)["on"]
                ess += 900
            else:
                pump = th_on
                ctl.update({"on": th_on, "since": ts, "debt": 0.0, "last": ts})
            qq = p_full if pump else 0.0
            t += (0.03 - 0.02 * (t - tout) + 0.12 * (_fz_w[0] * qq + prev)) / 4 + _fz_noise.gauss(0, 0.005)
            qsum += qq
            tsum += t
            ons += 900 if th_on else 0
        _fz["ind"][h], _fz["out"][h] = round(tsum / 4, 2), round(tout, 2)
        _fz["heat"][h], _fz["cop"][h] = round(qsum / 4 / c, 3), round(c, 2)
        _fz["sp"][h], _fz["on"][h] = sp, int(ons)
        if ess:
            _fz["ess"][h] = int(ess)
        hist = (hist + [qsum / 4])[-35:]
    state.update(t=t, hist=hist, th_on=th_on)


def _fz_learn(day, ess=True):
    end = _fz_start + day * 86400
    today = datetime.fromtimestamp(end, _tzA).date()
    th = thermostat.learn(thermostat.switch_events(_fz["rows"]), end)
    return _hh.learn(_fz["ind"], _fz["out"], _fz["heat"], None, None, None, _fz["cop"], _tzA, today, _fz_prof, _fz_shape(end),
                     thermo=th, on_s=dict(_fz["on"]), setpoint=dict(_fz["sp"]), ess_s=dict(_fz["ess"]) if ess else None)


_fz_state = {"t": 20.3, "hist": [0.0] * 35, "th_on": False, "ctl": {"on": False, "since": _fz_start, "debt": 0.0}}
_fz_run(0, _fz_days_th, None, _fz_state)
_fz_r0 = _fz_learn(_fz_days_th)
check("self-check in blocks: the thermostat house passes, the thermostat in the model, 6-hour blocks",
      _fz_r0["review"]["passed"] and (_fz_r0["review"]["thermostat"] or {}).get("used")
      and _fz_r0["review"]["block_hours"] == 6 and _fz_r0["review"]["ess_hours"] == 0)
_fz_plan = _hh.without_thermostat(_fz_r0["model"])
check("ESS Manager plans with the smooth controller: the thermostat out of its model, the stored model untouched",
      _fz_plan.get("thermostat") is None and _fz_r0["model"].get("thermostat") is not None
      and _hh.without_thermostat(None) is None and _hh.without_thermostat({"k": 1}) == {"k": 1})
_fz_run(_fz_days_th, _fz_days_ess, _fz_plan, _fz_state)
_fz_r1 = _fz_learn(_fz_days_th + _fz_days_ess)
check("floor control full: 10 days ESS Manager switching - the self-check still passes (stays in full)",
      _fz_r1["review"]["passed"] and _fz_r1["review"]["ess_hours"] >= 200
      and not ((_fz_r1["review"].get("recent") or {}).get("drift")))
_fz_r1n = _fz_learn(_fz_days_th + _fz_days_ess, ess=False)
check("floor control full: without knowing the hours ESS Manager switched, the blocks are played with the thermostat - worse",
      _fz_r1n["review"]["hour_error_kwh"] > _fz_r1["review"]["hour_error_kwh"])
_fz_series = _hh.day_series(datetime.fromtimestamp(_fz_start + (_fz_days_th + 2) * 86400, _tzA).date(), _tzA,
                            _fz["ind"], _fz["out"], _fz["heat"], None, None, None, _fz["sp"], _fz["ess"])
check("self-check: an hour ESS Manager switched at least half an hour is marked in the day's series",
      _fz_series is not None and all(_fz_series["ess"]) and not any(
          _hh.day_series(datetime.fromtimestamp(_fz_start + 30 * 86400, _tzA).date(), _tzA,
                         _fz["ind"], _fz["out"], _fz["heat"], None, None, None, _fz["sp"], _fz["ess"])["ess"]))
# a wrong model is still turned down: the heat loss off (the blocks) or the heat's effect off (the indoor temperature)
_fz_fit = _hh.fit_house
for _fz_name, _fz_key, _fz_f in (("heat loss x1.5", "k", 1.5), ("heat loss x0.6", "k", 0.6), ("heat effect x0.7", "g", 0.7)):
    def _fz_bad(*a, _k=_fz_key, _f=_fz_f, **kw):
        m = _fz_fit(*a, **kw)
        return {**m, _k: m[_k] * _f} if m else m
    _hh.fit_house = _fz_bad
    try:
        _fz_rb = _fz_learn(_fz_days_th + _fz_days_ess)
    finally:
        _hh.fit_house = _fz_fit
    check(f"self-check in blocks: a wrong model ({_fz_name}) doesn't pass", not _fz_rb["review"]["passed"])
# the runtime: the seconds ESS Manager switches the heat demand, per hour, kept and stored
_fz_rt = heatpump_runtime.HeatPumpRuntime()
_fz_t0 = 1794441600
for _k in range(0, 3600 + 1, 60):
    _fz_rt.note_ess(_fz_t0 + _k, True)
_fz_rt.note_ess(_fz_t0 + 3700, False)
_fz_rt.note_ess(_fz_t0 + 7200, True)
_fz_rt.note_ess(_fz_t0 + 7800, True)  # after a long pause: at most 120 s counted
_fz_rt2 = heatpump_runtime.HeatPumpRuntime()
_fz_rt2.restore(_fz_rt.as_store())
check("runtime: the seconds ESS Manager switched counted per hour (a gap at most 120 s), stored and restored",
      _fz_rt.thermostat_series("ess") == {_fz_t0: 3540, _fz_t0 + 3600: 60, _fz_t0 + 7200: 120}
      and _fz_rt2.thermostat_series("ess") == _fz_rt.thermostat_series("ess") and _fz_rt.ess_switches)

_fz_rt.house = {"model": _fz_r0["model"], "cop": None}
_fz_h0 = _fz_start + (_fz_days_th + _fz_days_ess) * 86400
_fz_in = [(3.0, None, None)] * 24
_fz_ph = _fz_rt.plan_heat(_fz_h0, 20.6, _fz_in, [21.0] * 24, 3.5)
_fz_sm = _hh.simulate(_fz_plan, 20.6, _fz_in, [21.0] * 24, _fz_rt.q_hist(_fz_h0, 3.0), None)
_fz_bl = _hh.simulate(_fz_r0["model"], 20.6, _fz_in, [21.0] * 24, _fz_rt.q_hist(_fz_h0, 3.0), None)
check("floor plan: always the smooth controller, also with the learned thermostat in the house model (no blocks)",
      _fz_ph["q_el"] == _fz_sm[1] and _fz_ph["q_el"] != _fz_bl[1])

# 2026.11.36: the switches needed depend on their spread - equal ones are enough after 5,
# scattered ones need more (the threshold known to 0.1 degC), one stray switch doesn't hold it up
_sw_now = 100 * 86400


def _sw_events(on_vals, off_vals):
    out = []
    for i, v in enumerate(on_vals):
        out.append([_sw_now - 86400 - i * 7200, 1, round(21.0 + v, 2), 21.0, 3000, 1])
    for i, v in enumerate(off_vals):
        out.append([_sw_now - 86400 - i * 7200 - 3600, 0, round(21.0 + v, 2), 21.0, 3000, 1])
    return out


_sw5 = thermostat.learn(_sw_events([-0.3] * 5, [0.2] * 7 + [0.1] * 2), _sw_now)
check("thermostat: equal switches - learned after 5 each way (before: 10)",
      _sw5["kind"] == "on_off" and _sw5["on_c"] == -0.3 and _sw5["off_c"] == 0.2
      and _sw5["needed_on"] == 5 and _sw5["needed_off"] == 5)
check("thermostat: 4 equal switches one way are not enough",
      thermostat.learn(_sw_events([-0.3] * 4, [0.2] * 9), _sw_now)["kind"] == "learning")
_sw_noisy = [-0.3, -0.15, -0.45, -0.1, -0.5, -0.3, -0.15, -0.45, -0.2, -0.4]
_sw_n = thermostat.learn(_sw_events(_sw_noisy, [0.2] * 10), _sw_now)
check("thermostat: switches 0.1-0.2 degC apart - more needed than 10, still learning",
      _sw_n["kind"] == "learning" and _sw_n["needed_on"] > 10 and _sw_n["needed_off"] == 5
      and _sw_n["sd_on_c"] > 0.1)
_sw_n2 = thermostat.learn(_sw_events(_sw_noisy * 2, [0.2] * 10), _sw_now)
check("thermostat: ... and learned once there are that many, the threshold their median",
      _sw_n2["kind"] == "on_off" and _sw_n2["on_c"] == -0.3 and len(_sw_noisy) * 2 >= _sw_n["needed_on"])
check("thermostat: one stray switch among equal ones doesn't hold the learning up",
      thermostat.learn(_sw_events([-0.3] * 5 + [-1.2], [0.2] * 6), _sw_now)["kind"] == "on_off")
check("thermostat: never more than 30 needed, never fewer than 5",
      thermostat.switches_needed([0.0, 2.0] * 20) == 30 and thermostat.switches_needed([0.0] * 50) == 5
      and thermostat.switches_needed([]) == 5)

# 2026.11.37: the self-check per test day in the diagnostics - newest first, what made the day special
_pd = _fz_r1["review"]["per_day"]
_pd_err = sum(r["error_kwh"] * 4 for r in _pd) / (4 * len(_pd))
check("self-check per day: every test day, newest first, adding up to the total error",
      len(_pd) == _fz_r1["review"]["days"] and [r["d"] for r in _pd] == sorted((r["d"] for r in _pd), reverse=True)
      and abs(_pd_err - _fz_r1["review"]["hour_error_kwh"]) < 0.002
      and all(r["ratio"] == round(r["error_kwh"] / r["pattern_kwh"], 2) for r in _pd if r["pattern_kwh"]))
check("self-check per day: the night setback seen (two changes, 19.5-21), the days ESS Manager switched marked",
      all(r["sp_changes"] == 2 and r["sp_min"] == 19.5 and r["sp_max"] == 21.0 for r in _pd)
      and _pd[0]["ess_hours"] == 24 and _pd[-1]["ess_hours"] == 0
      and sum(r["ess_hours"] for r in _pd) == _fz_r1["review"]["ess_hours"])

# 2026.11.38: the thermostat only played on days whose wanted temperature is known - days from
# before the thermostat's history are left out while it's used (they'd be switched around a guess)
def _fz_learn_sp(day, unknown_days):
    end = _fz_start + day * 86400
    today = datetime.fromtimestamp(end, _tzA).date()
    cut = _fz_start + unknown_days * 86400
    th = thermostat.learn(thermostat.switch_events(_fz["rows"]), end)
    return _hh.learn(_fz["ind"], _fz["out"], _fz["heat"], None, None, None, _fz["cop"], _tzA, today, _fz_prof, _fz_shape(end),
                     thermo=th, on_s=dict(_fz["on"]), setpoint={h: v for h, v in _fz["sp"].items() if h >= cut},
                     ess_s=dict(_fz["ess"]))


_ku = _fz_learn_sp(_fz_days_th + _fz_days_ess, 39)   # the wanted temperature known for the newest 10 of 14 test days
_ku8 = _fz_learn_sp(_fz_days_th + _fz_days_ess, 42)  # ... for the newest 7
check("self-check: days without a known wanted temperature left out while the thermostat is used, compared on the same days",
      _ku["review"]["thermostat"]["used"] and len(_ku["review"]["skipped_days"]) == 4
      and _ku["review"]["days"] == 10 and _ku["review"]["thermostat"]["days"] == 10 and len(_ku["review"]["per_day"]) == 10
      and all(d not in [r["d"] for r in _ku["review"]["per_day"]] for d in _ku["review"]["skipped_days"])
      # (2026.11.43) whether 10 days are enough follows their spread
      and _ku["review"]["passed"] == (_ku["review"]["days"] >= _ku["review"]["needed_days"]))
check("self-check: ... and fewer than 10 known days don't pass yet",
      _ku8["review"]["thermostat"]["used"] and len(_ku8["review"]["skipped_days"]) == 7
      and _ku8["review"]["days"] == 7 and not _ku8["review"]["passed"])
# 2026.11.43: the days the self-check needs follow their spread - each day's margin (0.9 x the
# pattern's error - the model's) on average 2 standard errors above zero, 6 to 14 days
def _nd_days(pairs):
    return [{"error_kwh": e, "pattern_kwh": p} for e, p in pairs]


_nd_steady = _hh.needed_days(_nd_days([(0.2, 0.6)] * 7))
_nd_spread = _hh.needed_days(_nd_days([(0.1, 0.6), (0.5, 1.0), (0.3, 0.3), (0.6, 0.4), (0.4, 0.6), (0.1, 0.5), (0.2, 0.5)]))
_nd_bad = _hh.needed_days(_nd_days([(0.6, 0.5)] * 8))
_nd_wild = _hh.needed_days(_nd_days([(0.1, 0.6), (0.6, 0.4), (0.1, 0.7), (0.5, 0.3), (0.2, 0.5), (0.5, 0.4)]))
check("self-check days needed: steady good days need only the minimum (6)",
      _nd_steady["needed_days"] == _hh.MIN_TEST_DAYS == 6 and _nd_steady["margin_sd_kwh"] == 0.0)
check("self-check days needed: scattered days need more - (2 x sd / mean)^2 rounded up",
      _nd_spread["needed_days"] == __import__("math").ceil((2 * _nd_spread["margin_sd_kwh"] / _nd_spread["margin_kwh"]) ** 2 - 1e-6)
      and _nd_spread["needed_days"] > 7)
check("self-check days needed: no margin on average - none (the gate fails anyway); too scattered - more than the window",
      _nd_bad["needed_days"] is None and _nd_bad["margin_kwh"] < 0
      and _nd_wild["needed_raw"] > _hh.TEST_DAYS and _nd_wild["needed_days"] == _hh.TEST_DAYS)
_gd_rev = {"days": 7, "passed": True}
_hh._gate_days(_gd_rev, _nd_days([(0.1, 0.6), (0.5, 1.0), (0.3, 0.3), (0.6, 0.4), (0.4, 0.6), (0.1, 0.5), (0.2, 0.5)]))
_gd_ok = {"days": 7, "passed": True}
_hh._gate_days(_gd_ok, _nd_days([(0.2, 0.6)] * 7))
_gd_wild = {"days": 14, "passed": True}
_hh._gate_days(_gd_wild, _nd_days([(0.1, 0.6), (0.6, 0.4), (0.1, 0.7), (0.5, 0.3), (0.2, 0.5), (0.5, 0.4)] * 2 + [(0.1, 0.6)] * 2))
check("self-check days needed: 7 steady days pass, 7 scattered days wait, days too scattered for the window wait",
      _gd_ok["passed"] and _gd_ok["needed_days"] == 6 and not _gd_rev["passed"] and _gd_rev["needed_days"] > 7
      and (_gd_wild["needed_raw"] <= _hh.TEST_DAYS or not _gd_wild["passed"]))
check("self-check days needed: the synthetic thermostat house - 14 days with this spread pass, 7 don't",
      _fz_r1["review"]["passed"] and _fz_r1["review"]["needed_days"] <= 14 and not _ku8["review"]["passed"])
check("self-check: all days known - none left out",
      _fz_r1["review"]["skipped_days"] == [] and _fz_r1["review"]["thermostat"]["days"] == 14)

# 2026.11.39: "Actief" also when the readback holds half of what ESS itself sent
def _st_sent(setpoint_w, sent_w, low=True, charge_speed_kw=5.5):
    return plans.compute_system_status(
        setpoint_w=setpoint_w, idle_setpoint_w=-15.0, cur_unit=21,
        full={"active": False, "phase": None}, neg={"active": False}, spike={"active": False},
        low={"active": True, "start_unit": 20, "end_unit": 24, "breach_unit": 30} if low else {"active": False},
        high={"active": False, "breach_unit": 999999} if low else
        {"active": True, "start_unit": 20, "end_unit": 24, "breach_unit": 30},
        battery_now_kwh=10.0, low_threshold_kwh=3.0, charge_speed_kw=charge_speed_kw, discharge_speed_kw=6.0,
        all_price=[0.20] * 96, sent_w=sent_w,
    )

check("status: night-limited charge (1.42 kW sent, read back) is Actief", _st_sent(1420.0, 1420.0) == "Actief")
check("status: same readback without a sent value stays Start charge (old rule)", _st_sent(1420.0, None) == "Start charge")
check("status: charge sent but not read back yet stays Start charge", _st_sent(-15.0, 1420.0) == "Start charge")
check("status: an idle value sent doesn't lower the threshold", _st_sent(1420.0, -15.0) == "Start charge")
check("status: never stricter than half the charge speed", _st_sent(2800.0, 7000.0) == "Actief")
check("status: discharge sent -1.5 kW, read back -1.4 kW is Actief", _st_sent(-1400.0, -1500.0, low=False) == "Actief")
check("status: discharge without a sent value stays Start discharge", _st_sent(-1400.0, None, low=False) == "Start discharge")

# 2026.11.40: with a deficit, cheap quarters from the grid on price alone -
# levels followed capped at 100%, and past a "full" hour only with a planned
# charge in between
def _sgs_deficit(base, buy, need_kwh, deficit, hrates=None, deadline=None):
    n = len(buy)
    holds = []
    chosen = plans._schedule_charge(
        [(deadline or n, need_kwh, True)], [1.5] * n, buy, buy, 0, n, 1.5, 0.9, 1, base, 0, 30.0,
        hold_rates=hrates if hrates is not None else [0.0] * n, hold_factor=0.95, holds_out=holds,
        deficit=deficit,
    )
    return chosen, holds

# a charge at the start overshoots the top in the plan (21.5 + 9 at hour 1), the battery
# drains, the sun brings it back to 29.8 (capped) - but 30.3 uncapped
_base1 = [22.0, 21.5, 21.0, 20.5, 20.0, 19.5, 18.5, 19.5, 20.8, 21.3, 21.0, 20.5]
_buy1 = [0.18] * 6 + [0.30] * 26 + [0.20] * 4 + [0.30] * 12
_c1, _h1 = _sgs_deficit(_base1, _buy1, 9.0, True, deadline=6)
_c1b, _h1b = _sgs_deficit(_base1, _buy1, 9.0, False, deadline=6)
check("deficit grid use: the charge is at the start", _c1 == list(range(6)) and _c1b == list(range(6)))
check("deficit grid use: a charge's overshoot above 100% doesn't block a cheap later quarter", set(range(32, 36)) <= set(_h1))
check("deficit grid use: without a deficit the old rule (uncapped) still holds back", not (set(range(32, 36)) & set(_h1b)))

# a charge at hours 1-2, the sun fills the battery at hour 9: a cheap quarter
# at hour 0 (the charge lies between it and the top - it then needs less) is
# taken from the grid, one at hour 6 (no charge before the top) isn't
_base2 = [12.0, 11.8, 11.6, 11.4, 11.2, 11.0, 10.8, 13.5, 16.5, 20.0, 19.7, 19.5]
_buy2 = [0.20] * 4 + [0.18] * 7 + [0.30] * 13 + [0.20] * 4 + [0.30] * 20
_c2, _h2 = _sgs_deficit(_base2, _buy2, 10.5, True, deadline=11)
_c2b, _h2b = _sgs_deficit(_base2, _buy2, 10.5, False, deadline=11)
check("deficit grid use: the planned charge lies at hours 1-2", _c2 == list(range(4, 11)))
check("deficit grid use: cheap quarter before the charge (battery full later) is taken from the grid",
      set(range(0, 4)) <= set(_h2))
check("deficit grid use: cheap quarter after the charge, before the top, is not",
      not (set(range(24, 28)) & set(_h2)))
check("deficit grid use: without a deficit the quarter before the charge stays out (old rule)",
      not (set(range(0, 4)) & set(_h2b)))

# 2026.11.41: status card - with nothing planned the three empty blocks share
# the row (no narrow strips); on a phone they stay low bars under each other
_tpl = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools", "cards_template.js"), encoding="utf-8").read()
check("status card: all blocks empty -> class all-none, blocks share the row",
      ".blocks.three.all-none > .block.none { flex: 1 1 0; }" in _tpl
      and '${allNone ? " all-none" : ""}' in _tpl
      and "blockHtml.every(" in _tpl)
check("status card: on a phone the all-none blocks keep flex none (under each other)",
      ".blocks.three.all-none > .block.none { flex: none; }" in _tpl)


# 2026.11.45: minimum floor temperature - the heat the floor gives off at it,
# the return setpoint that keeps the water there, the "too warm" limit
_mf_floor = {"u": 0.4, "delta": 4.0, "slab": False}
check("min floor: heat per hour = U x (minimum - wanted room), never below 0",
      floor_control.min_floor_heat(_mf_floor, 23.0, [21.0, 20.0, 24.0]) == [0.8, 1.2, 0.0])
check("min floor: off (0 or None) gives no heat",
      floor_control.min_floor_heat(_mf_floor, 0.0, [21.0]) == [] and floor_control.min_floor_heat(_mf_floor, None, [21.0]) == [])
check("min floor: return setpoint = minimum - half the supply-return difference, rounded up to the step",
      floor_control.min_floor_setpoint(_mf_floor, 23.0, 0.5) == 21.0
      and floor_control.min_floor_setpoint({**_mf_floor, "delta": 3.7}, 23.0, 0.5) == 21.5
      and floor_control.min_floor_setpoint(_mf_floor, 0.0, 0.5) is None)
check("min floor: limit = mean wanted room + mean steady heat / U",
      floor_control.min_floor_limit(_mf_floor, [21.0] * 12 + [19.0] * 12, [1.0] * 12 + [0.6] * 12) == 22.0)
check("min floor: limit without the floor model is unknown",
      floor_control.min_floor_limit({"u": None}, [21.0], [1.0]) is None)
_mf_house = {"a": 0.0, "k": 0.004, "g": 0.06, "kw": None, "ks": 0.03, "kg": 0.0, "tau": 2.0, "qmax": 4.0, "thermal": True}
_mf_in = [(5.0, 0.0, 0.0)] * 72
_mf_ss = heatpump_house.steady_heat(_mf_house, None, _mf_in, [21.0] * 72)
check("min floor: steady heat = heat loss / what a kW adds", abs(_mf_ss[0] - 0.004 * 16 / 0.06) < 1e-3)
_mf_t, _mf_q = heatpump_house.simulate(_mf_house, 21.0, _mf_in, [21.0] * 72, [_mf_ss[0]] * 35, None)
check("min floor: the smooth controller settles on the steady heat", abs(_mf_q[-1] - _mf_ss[0]) < 0.02)
check("min floor: sun lowers the steady heat",
      heatpump_house.steady_heat(_mf_house, None, [(5.0, 0.0, 1.0)], [21.0])[0] < _mf_ss[0])
_mf_t2, _mf_q2 = heatpump_house.simulate({**_mf_house, "q_min": [2.0] * 72}, 21.0, _mf_in, [21.0] * 72, [_mf_ss[0]] * 35, None)
check("min floor: with q_min the controller never gives less and the room rises above the target",
      min(_mf_q2) >= 2.0 - 1e-6 and _mf_t2[-1] > 21.5)
_mf_t3, _ = heatpump_house.simulate({**_mf_house, "q_min": [2.0] * 72}, 21.0, _mf_in, None, [_mf_ss[0]] * 35, None,
                                    fixed_q=[0.5] * 72)
_mf_t4, _ = heatpump_house.simulate(_mf_house, 21.0, _mf_in, None, [_mf_ss[0]] * 35, None, fixed_q=[0.5] * 72)
check("min floor: q_min is ignored when the heat is given (self-check with measured heat)", _mf_t3 == _mf_t4)
_mf_rt = heatpump_runtime.HeatPumpRuntime()
check("min floor: runtime without a minimum keeps the model itself", _mf_rt.with_floor_min(_mf_house, _mf_in, [21.0] * 72, None) is _mf_house)
_mf_rt.floor_min = {"t": 23.0, "k": _mf_floor["u"], "measured": False}
_mf_m = _mf_rt.with_floor_min(_mf_house, _mf_in[:3], [21.0, 20.0, 24.0], None)
check("min floor: runtime adds q_min per hour from the wanted room (thermal model)",
      _mf_m["q_min"] == [0.8, 1.2, 0.0] and "q_min" not in _mf_house)
_mf_rt.floor_min = {"t": 23.0, "k": 0.6, "measured": True}
check("min floor (2026.11.61): with a floor sensor planned with the screed's k against the wanted room",
      _mf_rt.with_floor_min(_mf_house, _mf_in[:2], [21.0, 21.0], None)["q_min"] == [1.2, 1.2])
_mf_rt.floor_min = {"t": 23.0, "k": _mf_floor["u"], "measured": False}
check("min floor: an electricity model gets the heat divided by the COP",
      _mf_rt.with_floor_min({**_mf_house, "thermal": False}, _mf_in[:1], [21.0], None, 4.0)["q_min"] == [0.2])

_mf_lim = floor_control.min_floor_limit(_mf_floor, [21.0] * 24, _mf_ss[:24])
_mf_lo = heatpump_house.simulate({**_mf_house, "q_min": floor_control.min_floor_heat(_mf_floor, _mf_lim - 0.5, [21.0] * 72)},
                                 21.0, _mf_in, [21.0] * 72, [_mf_ss[0]] * 35, None)[0]
_mf_hi = heatpump_house.simulate({**_mf_house, "q_min": floor_control.min_floor_heat(_mf_floor, _mf_lim + 1.0, [21.0] * 72)},
                                 21.0, _mf_in, [21.0] * 72, [_mf_ss[0]] * 35, None)[0]
check("min floor: below the limit the room stays on its target, above it the house gets too warm",
      abs(_mf_lo[-1] - 21.0) < 0.05 and _mf_hi[-1] > 21.5)

# 2026.11.46: a charge block stops lower when the sun after it (before the next block) would take the battery
# over the top - it keeps its quarters (minimum length) but stops earlier on its level; never so low that an
# hour in between drops under the floor given (the threshold plus the Safety buffer)
_so_base = [20.0, 22.0, 25.0, 28.0, 29.5, 29.0, 27.0]
_so = plans._charge_blocks([4, 5, 6], [1.5] * 12, 4.5, _so_base, 20.0, 0, 0, 30.0, floor_kwh=10.0)
check("sun after a block: it stops 4.0 lower (0.5 of its 4.5 kWh, at 22.0: the sun then fills it to exactly 30)",
      len(_so) == 1 and _so[0]["kwh"] == 0.5 and _so[0]["target_level_kwh"] == 22.0)
_so_old = plans._charge_blocks([4, 5, 6], [1.5] * 12, 4.5, _so_base, 20.0, 0, 0, 30.0)
check("sun after a block: ... without a floor given (full charge) unchanged", _so_old[0]["kwh"] == 4.5)
_so_dip = plans._charge_blocks([4, 5, 6], [1.5] * 12, 4.5, [20.0, 12.0, 8.0, 7.0, 29.5, 29.0], 20.0, 0, 0, 30.0,
                               floor_kwh=10.0)
check("sun after a block: ... a dip before the sun keeps it at the floor (7.0 + 4.5 -> 1.5 kWh room, not 4.0)",
      abs(_so_dip[0]["kwh"] - 3.0) < 1e-6)
_so_next = plans._charge_blocks([4, 5, 6, 16, 17], [1.5] * 24, 6.0, [20.0, 22.0, 24.0, 25.0, 26.5, 29.0], 20.0, 0, 0,
                                30.0, floor_kwh=10.0)
check("sun after a block: ... only the hours up to the next block count: the first keeps its 4.5 kWh, the second "
      "(1.5 kWh, the sun after it fills the battery anyway) goes", abs(_so_next[0]["kwh"] - 4.5) < 1e-6 and len(_so_next) == 1)

# 2026.11.46: the high side of the solar forecast for the diagnostics - Helios p90 per quarter (null without a
# band yet), Solcast pv_estimate90; summed over the entities, an hour one of them lacks is None
_p9_now = datetime(2026, 11, 14, 12, 10)
_p9_h = {"forecast": [{"datetime": "2026-11-14T12:00:00", "watts": 2000.0, "p10": 1500.0, "p90": 2400.0},
                      {"datetime": "2026-11-14T12:15:00", "watts": 2000.0, "p10": 1500.0, "p90": 2800.0},
                      {"datetime": "2026-11-14T13:00:00", "watts": 1000.0, "p10": None, "p90": None}]}
_p9_s = {"detailedHourly": [{"period_start": "2026-11-14T12:00:00", "pv_estimate": 1.0, "pv_estimate90": 1.5},
                            {"period_start": "2026-11-14T13:00:00", "pv_estimate": 0.5, "pv_estimate90": 0.8}]}
_p9 = forecasting.solar_p90_forecast([_p9_h, _p9_s], _p9_now, 3)
check("solar p90: Helios p90 (mean of the hour's quarters) + Solcast pv_estimate90; an hour without Helios' band is None",
      _p9 == [round(2.6 + 1.5, 4), None, None])
check("solar p90: ... no band anywhere -> None; the normal forecast reads as before",
      forecasting.solar_p90_forecast([{"forecast": [{"datetime": "2026-11-14T12:00:00", "watts": 5.0, "p90": None}]}],
                                     _p9_now, 3) is None
      and forecasting.solar_points_from_attributes(_p9_h)[0]["pv_estimate"] == 2.0
      and forecasting.solar_points_from_attributes(_p9_s) == _p9_s["detailedHourly"])

# 2026.11.47: the high side of the solar forecast (p90) as room after a block - the extra sun per hour (never
# negative, the current hour 0: its p90 only covers the later quarters), added up from the block's end for
# the peak; the floor check stays on the forecast itself
check("solar extra p90: p90 - forecast per hour, never negative; the current hour and hours without a band 0",
      forecasting.solar_extra_p90([0.3, 1.5, 0.8, None], [0.4, 1.0, 1.0, 0.5]) == [0.0, 0.5, 0.0, 0.0]
      and forecasting.solar_extra_p90(None, [1.0]) is None)
_px_base = [20.0, 22.0, 25.0, 27.0, 28.0, 27.5, 26.0]
_px0 = plans._charge_blocks([4, 5, 6], [1.0] * 12, 3.0, _px_base, 20.0, 0, 0, 30.0, floor_kwh=10.0)
_px1 = plans._charge_blocks([4, 5, 6], [1.0] * 12, 3.0, _px_base, 20.0, 0, 0, 30.0, floor_kwh=10.0,
                            sun_extra=[0.0, 0.0, 0.5, 0.5, 0.5, 0.0, 0.0])
check("p90 room: without it the block keeps 2.0 of 3.0 (forecast peak 28 + 3 -> 1 over); with 1.5 extra sun "
      "by the peak it stops 1.5 lower still (0.5)", abs(_px0[0]["kwh"] - 2.0) < 1e-6 and abs(_px1[0]["kwh"] - 0.5) < 1e-6)
_px_dip = plans._charge_blocks([4, 5, 6], [1.0] * 12, 3.0, [20.0, 12.0, 10.5, 9.5, 28.0, 27.0], 20.0, 0, 0, 30.0,
                               floor_kwh=10.0, sun_extra=[0.0, 0.0, 0.0, 0.0, 3.0, 0.0])
check("p90 room: ... the floor check stays on the forecast (dip 9.5 + 3.0 -> room 2.5 above 10, not more)",
      abs(_px_dip[0]["kwh"] - 0.5) < 1e-6)
# a later block that starts while the battery would already be full doesn't end the hours looked at (it can't
# make room); one with room does
_pw = plans._charge_blocks([4, 5, 6, 16, 17], [1.0] * 24, 5.0, [20.0, 24.0, 27.0, 28.5, 29.5, 28.0], 20.0, 0, 0,
                           30.0, floor_kwh=10.0)
check("later block at the top: the first block still sees the sun past it (stops lower: 3.0 -> 0.5 kWh)",
      abs(_pw[0]["kwh"] - 0.5) < 1e-6)
_pw2 = plans._charge_blocks([4, 5, 6, 16, 17], [1.0] * 24, 5.0, [20.0, 22.0, 23.0, 23.5, 29.5, 28.0], 20.0, 0, 0,
                            30.0, floor_kwh=10.0)
check("later block with room: the hours stop at it, the first block keeps its 3.0 kWh", abs(_pw2[0]["kwh"] - 3.0) < 1e-6)

# 2026.11.47: Solcast's day sensors each cover their own day - an entity that doesn't cover an hour adds nothing
# (up to then every hour of such a setup was None: the other day sensors had no p90 for it)
_p9_d1 = {"detailedHourly": [{"period_start": "2026-11-14T12:00:00", "pv_estimate": 1.0, "pv_estimate90": 1.4}]}
_p9_d2 = {"detailedHourly": [{"period_start": "2026-11-14T13:00:00", "pv_estimate": 0.5, "pv_estimate90": 0.7}]}
_p9_d3 = {"detailedHourly": [{"period_start": "2026-11-14T13:00:00", "pv_estimate": 0.5}]}
check("solar p90: Solcast day sensors - each hour from the sensor that covers it; an hour nobody covers is None",
      forecasting.solar_p90_forecast([_p9_d1, _p9_d2], _p9_now, 3) == [1.4, 0.7, None])
check("solar p90: ... an hour a sensor has a forecast but no p90 for stays None",
      forecasting.solar_p90_forecast([_p9_d1, _p9_d3], _p9_now, 3) == [1.4, None, None])

# 2026.11.48: predictions from the plug-in log per block in which the car is
# plugged in (more than half the weeks), not per plug-in hour
_F = datetime(2026, 11, 20, tzinfo=_ams2)  # a Friday
def _flog(spans, choice=None, deadline=None, kwh=8.0, car="c1"):
    out = []
    for w, on, off in spans:
        d = _F - timedelta(weeks=w)
        a = datetime.combine(d.date(), datetime.min.time(), tzinfo=_ams2) + on
        b = datetime.combine(d.date(), datetime.min.time(), tzinfo=_ams2) + off
        dl = int((datetime.combine(d.date(), datetime.min.time(), tzinfo=_ams2) + deadline).timestamp()) if deadline else None
        out.append({"car": car, "on": int(a.timestamp()), "off": int(b.timestamp()), "kwh": kwh, "choice": choice, "deadline": dl})
    return out
_hm = lambda h, m=0: timedelta(hours=h, minutes=m)
_fri = _flog([(1, _hm(17, 10), _hm(31, 30)), (2, _hm(19, 40), _hm(32, 15)), (3, _hm(21, 5), _hm(31, 45)),
              (4, _hm(18, 20), _hm(33)), (5, _hm(22, 10), _hm(31, 10))])
_cf = ev.detect_connections(_fri, [_F], 6, 1, 6, 16, _ams2)
_t = lambda e: datetime.fromtimestamp(e, _ams2).strftime("%a %H:%M")
check("log blocks: Friday plug-ins 17:10-22:10 (over two hours apart) -> one 'full by' session from 21:15 to Sat 07:30, from 17:10 on",
      len(_cf) == 1 and _cf[0]["mode"] == "deadline" and _t(_cf[0]["start"]) == "Fri 21:15"
      and _t(_cf[0]["deadline"]) == "Sat 07:30" and _t(_cf[0]["plug_from"]) == "Fri 17:10"
      and _cf[0]["weeks"] == 5 and _cf[0]["kwh"] == 8.0 and _cf[0]["id"] == "h:2026-11-20T21")
check("log blocks: only 3 of 6 weeks -> no session", ev.detect_connections(_fri[:3], [_F], 6, 1, 6, 16, _ams2) == [])
_two = _flog([(w, _hm(8), _hm(12)) for w in (1, 2, 3, 4)] + [(w, _hm(18), _hm(23)) for w in (2, 3, 4, 5)], kwh=3.0)
_c2 = ev.detect_connections(_two, [_F], 6, 1, 6, 16, _ams2)
check("log blocks: a morning and an evening block -> two sessions",
      [_t(c["start"]) for c in _c2] == ["Fri 08:00", "Fri 18:00"])
check("log blocks: a block under an hour is no session",
      ev.detect_connections(_flog([(w, _hm(18), _hm(18, 40)) for w in (1, 2, 3, 4)]), [_F], 6, 1, 6, 16, _ams2) == [])
_dl9 = ev.detect_connections(_flog([(w, _hm(18), _hm(31, 30)) for w in (1, 2, 3, 4)], "deadline", _hm(33)), [_F], 6, 1, 6, 16, _ams2)
_dl6 = ev.detect_connections(_flog([(w, _hm(18), _hm(31, 30)) for w in (1, 2, 3, 4)], "deadline", _hm(30)), [_F], 6, 1, 6, 16, _ams2)
check("log blocks: the chosen 'full by' time at most the block's end (09:00 chosen, gone at 07:30 -> 07:30; 06:00 stays)",
      _t(_dl9[0]["deadline"]) == "Sat 07:30" and _t(_dl6[0]["deadline"]) == "Sat 06:00")
_long = ev.detect_connections(_flog([(w, _hm(18), _hm(80)) for w in (1, 2, 3, 4)]), [_F], 6, 1, 6, 16, _ams2)
check("log blocks: a car plugged in for days -> followed 36 hours (full by Sat 12:00)",
      len(_long) == 1 and _t(_long[0]["deadline"]) == "Sat 12:00")
_dup = _flog([(w, _hm(18), _hm(22)) for w in (1, 2, 3)] + [(w, _hm(19), _hm(21)) for w in (1, 2, 3)])
check("log blocks: two connections in one week count as one week (3 weeks -> none)",
      ev.detect_connections(_dup, [_F], 6, 1, 6, 16, _ams2) == [])
_short = ev.detect_connections(_flog([(w, _hm(18), _hm(20)) for w in (1, 2, 3, 4)], kwh=6.0), [_F], 6, 1, 6, 16, _ams2)
check("log blocks: no choice and a block too short to wait -> fixed at the max from the block's start",
      _short[0]["mode"] == "fixed" and _short[0]["current_a"] == 16 and _t(_short[0]["start"]) == "Fri 18:00")
# plugging in at the earliest plug-in of the block takes it over (before 2026.11.48 only from 2 hours before its start)
_vrtP = ev_runtime.EvRuntime()
_vrtP.morning_day = "2026-11-03"
_vrtP.update(_vconf, _vn, _ams2, 6, [0.0] * 121, 0.0, 500.0, victron=_vin(False))
_predP = {"id": "h:block", "start": _hE + 4 * 3600, "kwh": 12.0, "mode": "fixed", "current_a": 10, "label": ev.LABEL_HISTORY,
          "enabled": True, "car": None, "plug_from": int(_vn.timestamp()) - 600}
_vrtP2 = _copy.deepcopy(_vrtP)
_vrtP._victron_track([_predP], True, "connected", 500.0, int(_vn.timestamp()), 10.0)
_vrtP2._victron_track([{k: v for k, v in _predP.items() if k != "plug_from"}], True, "connected", 500.0, int(_vn.timestamp()), 10.0)
check("log blocks: plugged in 4 hours before the block, after its earliest plug-in -> taken over; without plug_from not",
      _vrtP.flow.get("adopted") == "h:block" and _vrtP2.flow.get("adopted") is None)
# with a charger of its own no predictions from the charging energy (they'd follow the planned 'full by' hours)
_vrtH = ev_runtime.EvRuntime()
_vrtH.history = (_evh, _sur)
_nH = datetime(2026, 10, 12, 9, 0, tzinfo=_ams2)
_, _aH = _vrtH.update({**_vconf, "predict": True}, _nH, _ams2, 6, [0.0] * 121, 0.0, 0.0, victron=_vin(False))
_vrtH2 = ev_runtime.EvRuntime()
_vrtH2.history = (_evh, _sur)
_, _aH2 = _vrtH2.update({**_vconf, "predict": True}, _nH, _ams2, 6, [0.0] * 121, 0.0, 0.0)
check("charger with a plug-in log: no predictions from the charging energy before six weeks of log; without a charger there are",
      not any(x["id"].startswith("h:") for x in _aH["sessions"]) and any(x["id"].startswith("h:2026-10-12T18") for x in _aH2["sessions"]))
check("log blocks: the attribute shows from when plugging in takes a predicted session over",
      bool(_aH2["sessions"]) and all("plug_from" in x for x in _aH2["sessions"]))


# --- 2026.11.49: EV card state-of-charge controls (number pad, -/+, quick picks) ---
with open(os.path.join(_REPO_ROOT, "tools", "cards_template.js"), encoding="utf-8") as _fh_soc:
    _soc_src = _fh_soc.read()
check("EV card: state of charge and target sit one under the other (no grid2 around them)",
      _soc_src.count('<div class="socs">') == 2 and "_pslider(\"soc\"" not in _soc_src and "_slider(\"start_soc\"" not in _soc_src)
check("EV card: the value is a field that opens the number pad, with - and + and quick picks for the target",
      'inputmode="numeric"' in _soc_src and 'data-step="-1"' in _soc_src and 'data-step="1"' in _soc_src
      and "[60, 70, 80, 90, 100]" in _soc_src and 'this._socCtl("data-ps", "target", "ptarget"' in _soc_src
      and 'this._socCtl("data-s", "target_soc", "target_soc"' in _soc_src)
check("EV card: no redraw while a state of charge is being typed, and -/+/field/quick picks go through the slider's apply",
      'active.classList.contains("num")) return;' in _soc_src and _soc_src.count("socWire(el, apply);") == 2)


# --- 2026.11.50: reference price of the last week (while tomorrow's prices aren't known) ---
from datetime import date as _rp_date
_rp_day = [0.30] * 24 + [0.20] * 24 + [0.40] * 48          # 6 cheapest hours = 0.20 + 0.30 / ... -> 0.20 x6
check("reference: a day's value is the average of its 6 cheapest hours", abs(price_reference.day_value(_rp_day) - 0.20) < 1e-9)
check("reference: a day with fewer than 20 hours known has no value", price_reference.day_value([0.2] * 76 + [None] * 20) is None)
_rp_vals = {"2026-03-03": 0.20, "2026-03-04": 0.22, "2026-03-05": 0.21, "2026-03-06": 0.30, "2026-03-07": 0.28,
            "2026-03-08": 0.25, "2026-03-09": 0.26, "2026-03-10": 0.10, "2026-02-20": 0.05}
check("reference: median of the 7 days before today (today and older days left out)",
      abs(price_reference.reference(_rp_vals, _rp_date(2026, 3, 10)) - 0.25) < 1e-9)
check("reference: fewer than 3 days -> none",
      price_reference.reference({"2026-03-09": 0.2, "2026-03-08": 0.2}, _rp_date(2026, 3, 10)) is None)
check("reference: one very cheap day doesn't drag it down (median)",
      abs(price_reference.reference({"2026-03-07": 0.30, "2026-03-08": 0.31, "2026-03-09": -0.20}, _rp_date(2026, 3, 10)) - 0.30) < 1e-9)
check("reference: only with more than 6 hours of known prices left and not empty within 12 hours",
      price_reference.active_reason(0.3, 14.0, 20) == "active"
      and price_reference.active_reason(0.3, 38.0, 20) == "active"
      and price_reference.active_reason(0.3, 6.0, 20) == "prices_late"
      and price_reference.active_reason(0.3, 14.0, 12) == "empty_soon"
      and price_reference.active_reason(0.3, 14.0, None) == "active"
      and price_reference.active_reason(None, 14.0, None) == "too_few_days")
check("reference: hours of known prices left",
      price_reference.known_hours_left(192, 95, 50, 0) == (192 - 95) / 4 - 5 / 60
      and price_reference.known_hours_left(96, 72, 0) == 6.0)
# the same prices one minute before and after midnight: as many hours left,
# so the same decision (the plan doesn't change at midnight)
_km_pre = price_reference.known_hours_left(192, 95, 59, 30)
_km_post = price_reference.known_hours_left(96, 0, 0, 30)
check("reference: midnight changes nothing (same hours left, same reason, same night estimate)",
      abs(_km_pre - _km_post) < 0.02
      and price_reference.active_reason(0.3, _km_pre, None) == price_reference.active_reason(0.3, _km_post, None) == "active"
      and price_reference.night_estimate([0.3] * 92 + [0.4, 0.38, 0.39, 0.41], _km_pre)
      == price_reference.night_estimate([0.3] * 92 + [0.4, 0.38, 0.39, 0.41], _km_post) == 0.38)
check("reference: hours below the threshold", price_reference.hours_below([20, 15, 8.9, 5], 9.0) == 2
      and price_reference.hours_below([20, 15], 9.0) is None)


def _rp_sched(req, ref, hrate=0.3):
    n = len(_rp_buy)
    holds = []
    chosen = plans._schedule_charge(
        req, [1.5] * n, _rp_buy, _rp_buy, 0, n, 1.5, 0.95, 1, [15.0] * 13, 0, 30.0,
        hold_rates=[hrate] * n, hold_factor=0.95, holds_out=holds, deficit=True, price_ref=ref)
    return chosen, holds


# a dear day: every known quarter 0.48-0.55, a need after the known prices (soft)
_rp_buy = [0.50] * 16 + [0.48] * 8 + [0.55] * 24
_rp_c0, _rp_h0 = _rp_sched([(60, 6.0, True)], None)
_rp_c1, _rp_h1 = _rp_sched([(60, 6.0, True)], 0.40)
_rp_c2, _rp_h2 = _rp_sched([(20, 10.0, True)], 0.40)
_rp_c4, _ = _rp_sched([(60, 6.0, True)], None, hrate=0.0)
_rp_c5, _ = _rp_sched([(60, 6.0, True)], 0.40, hrate=0.0)
check("reference: without it a dear day takes the house from the grid for a need after the known prices",
      bool(_rp_h0))
check("reference: without it (no house from the grid) a dear day charges for after the known prices", bool(_rp_c4))
check("reference: below today's prices - no house from the grid and no soft charge", not _rp_c1 and not _rp_h1 and not _rp_c5)
check("reference: a hard need (before the end of the known prices) is still met, charge included",
      bool(_rp_c2) and bool(_rp_h2))
_rp_c3, _rp_h3 = _rp_sched([(60, 6.0, True)], 0.70)
check("reference: above today's prices it changes nothing", _rp_c3 == _rp_c0 and _rp_h3 == _rp_h0)


# the savings keep a day's prices read from the recorder too (2026.11.50 - the reference reads them)
import asyncio as _rp_aio
from datetime import timezone as _rp_tz
_rp_sv = savings.SavingsData()
_rp_now = datetime(2026, 3, 10, 9, 0, tzinfo=_rp_tz.utc)
_rp_d0 = datetime(2026, 3, 9, 0, 0, tzinfo=_rp_tz.utc).timestamp()

async def _rp_stats(ids, start, end):
    return {}

async def _rp_prices(start, end):
    return [(_rp_d0 - 3600 + 900 * q, 0.1 + q / 1000) for q in range(100)]

_rp_aio.run(_rp_sv.async_fill(_rp_now, 1, {"import": ["sensor.x"]}, _rp_stats, _rp_prices, lambda p, d: p))
check("savings: a day's prices from the recorder are kept (for the reference price)",
      len(_rp_sv.prices.get("2026-03-09") or []) == 96 and abs(_rp_sv.prices["2026-03-09"][0] - 0.104) < 1e-9)


# manual EV charging (2026.11.52): which button the charger matches, the Victron's values, the grid offset
ev_manual = _load("ev_manual")
_em = ev_manual
check("manual EV: zappi Eco/Fast/Stopped -> slow/fast/off, Eco+ none",
      [_em.active_action("zappi", m, None, None, 6, 13) for m in ("Eco", "Fast", "Stopped", "Eco+")] == ["slow", "fast", "off", None])
check("manual EV: Victron charging off -> off; manual at min/max -> slow/fast; auto mode or between -> none",
      _em.active_action("victron", "auto", False, 10, 6, 13) == "off"
      and _em.active_action("victron", "manual", True, 6, 6, 13) == "slow"
      and _em.active_action("victron", "manual", True, 13.0, 6, 13) == "fast"
      and _em.active_action("victron", "auto", True, 13, 6, 13) is None
      and _em.active_action("victron", "manual", True, 10, 6, 13) is None
      and _em.active_action("victron", "manual", None, 10, 6, 13) is None)
check("manual EV: min = max counts as fast", _em.active_action("victron", "manual", True, 13, 13, 13) == "fast")
check("manual EV: Victron slow/fast = manual at min/max, charging on; off = charging off, mode left",
      _em.victron_target("slow", 6, 13) == {"mode": "manual", "charge": True, "current": 6, "why": "manual_slow"}
      and _em.victron_target("fast", 6, 13)["current"] == 13
      and _em.victron_target("off", 6, 13)["mode"] is None and _em.victron_target("off", 6, 13)["charge"] is False)
check("manual EV: from the grid the setpoint covers what the car takes, from the battery nothing",
      _em.grid_offset_kw("grid", 2990) == 3.0 and _em.grid_offset_kw("battery", 2990) == 0.0
      and _em.grid_offset_kw("grid", 20) == 0.0 and _em.grid_offset_kw("grid", None) == 0.0)



# the grid setpoint by hand on the status card (2026.11.53): range, step, quick picks, conversion
_mr = control.manual_range("kW", "charge_positive", -20.0, 20.0, 1.0, 15.0, 15.0)
check("manual setpoint: kW entity +/-20, step 1, quick +/-20 and +/-12 (80 % of 15)",
      _mr == {"min_kw": -20.0, "max_kw": 20.0, "step_kw": 1.0, "quick_kw": [-20.0, -12.0, 12.0, 20.0]})
_mr = control.manual_range("W", "charge_positive", -10000.0, 10000.0, 1.0, 1.7, 2.8)
check("manual setpoint: W entity capped by its own +/-10000 W, step at least 100 W, quick rounded towards 0",
      _mr == {"min_kw": -10.0, "max_kw": 10.0, "step_kw": 0.1, "quick_kw": [-10.0, -2.2, 1.3, 10.0]})
_mr = control.manual_range("W", "discharge_positive", -30000.0, 5000.0, None, 5.0, 5.0)
check("manual setpoint: discharge-positive entity range flipped (+5000 W = -5 kW), no entity limit past 20 kW",
      _mr["min_kw"] == -5.0 and _mr["max_kw"] == 20.0 and _mr["quick_kw"] == [-5.0, -4.0, 4.0, 20.0])
check("manual setpoint: value in the output's unit, sign and step, within +/-20 kW",
      control.manual_value(3.456, "W", "charge_positive", 10) == 3460.0
      and control.manual_value(5.6, "kW", "discharge_positive", 1) == -6.0
      and control.manual_value(25, "W", "charge_positive", 1) == 20000.0)



# wind from the weather entity (2026.11.54): hourly means, journal days, the day model's rule
import random as _wn_rand
from datetime import date as _wn_date, timedelta as _wn_td, timezone as _wn_tz
_wn_h0 = 1_000_000 * 3600
_wn = heatpump.wind_hours([(_wn_h0 - 60, 4.0, 350.0), (_wn_h0 + 1800, 8.0, 10.0)], _wn_h0, _wn_h0 + 3600)
check("weather wind: an hour's mean speed over its samples (held until the next state)",
      _wn.get(_wn_h0, [None])[0] == 6.0)
check("weather wind: the direction as a vector - 350 and 10 give about north (towards the stronger 10), not 180",
      _wn[_wn_h0][1] is not None and 0.0 < _wn[_wn_h0][1] < 6.0)
check("weather wind: no samples before an hour -> no hour", heatpump.wind_hours([(_wn_h0 + 7200, 3.0, 90.0)], _wn_h0, _wn_h0 + 3600) == {})
check("weather wind: a compass text isn't a bearing, a number is", heatpump.bearing("NW") is None and heatpump.bearing("370") == 10.0)
_wn_tzz = _wn_tz.utc
_wn_start = heatpump.local_day_start(_wn_date(2026, 11, 10), _wn_tzz)
_wn_hist = {str(_wn_start + i * 3600): [5.0, 270.0] for i in range(14)}
_wn_j = [{"d": "2026-11-10", "e": 4.0, "t": 6.0}, {"d": "2026-11-11", "e": 4.0, "t": 6.0},
         {"d": "2026-11-09", "e": 4.0, "t": 6.0, "w": 3.0}]
_wn_n = heatpump.fill_wind_days(_wn_j, _wn_hist, _wn_tzz)
check("weather wind: a day with 12+ hours gets w and wd; one without stays empty; a day with w keeps it",
      _wn_j[0].get("w") == 5.0 and _wn_j[0].get("wd") == 270.0 and "w" not in _wn_j[1] and _wn_j[2]["w"] == 3.0
      and _wn_j[2].get("wd") is None and _wn_n == 2)
# the day model: 120 cool days, wind only on the last N; kWh = 0.6 x HDD x (1 + 0.04 x wind)
def _wn_journal(n_wind, w_missing_as=None):
    rng = _wn_rand.Random(7)
    rows = []
    d0 = _wn_date(2026, 7, 1)
    for i in range(140):
        t = 3.0 + 8.0 * rng.random()
        w = 2.0 + 10.0 * rng.random()
        hdd = max(0.0, 14.0 - t)
        row = {"d": (d0 + _wn_td(days=i)).isoformat(), "t": round(t, 2), "e": round(0.1 + 0.6 * hdd * (1 + 0.04 * w), 3)}
        if i >= 140 - n_wind:
            row["w"] = round(w, 2)
        rows.append(row)
    return rows
_wn_today = _wn_date(2026, 7, 1) + _wn_td(days=140)
_wn_m20 = heatpump.fit(_wn_journal(20), _wn_today)
_wn_m25 = heatpump.fit(_wn_journal(25), _wn_today)
check("day model: wind not used with 20 cool days with wind out of 140", _wn_m20 is not None and not _wn_m20["use"].get("wind"))
check("day model: wind used from 21 cool days with wind (median for the others)",
      _wn_m25 is not None and _wn_m25["use"].get("wind") and _wn_m25["use"].get("w_med") is not None)
_wn_sum = heatpump.summary(_wn_m25) if _wn_m25 else {}
check("day model: the learned wind term is positive (more heat with wind)",
      (_wn_sum.get("wind_kwh_per_ms_degree") or 0) > 0)
_wn_m60 = heatpump.fit(_wn_journal(140), _wn_today)
check("day model: with wind on every day the term is close to the truth (0.6 x 0.04 = 0.024)",
      _wn_m60 is not None and abs(heatpump.summary(_wn_m60)["wind_kwh_per_ms_degree"] - 0.024) < 0.006)
_wn_old = {**_wn_m60, "use": {k: v for k, v in _wn_m60["use"].items() if k != "w_med"}}
check("day model: a model stored before 2026.11.54 (no w_med) still predicts a day without wind as 0 m/s",
      abs(heatpump.predict_row(_wn_old, {"d": "x", "t": 5.0}, 5.0)
          - heatpump.predict_row(_wn_old, {"d": "x", "t": 5.0, "w": 0.0}, 5.0)) < 1e-9)



# (2026.11.55) speed and direction each on their own (different entities)
_wn2 = heatpump.wind_hours([(_wn_h0 - 60, None, 200.0)], _wn_h0, _wn_h0 + 3600)
_wn3 = heatpump.wind_hours([(_wn_h0 - 60, 7.0, None)], _wn_h0, _wn_h0 + 3600)
check("weather wind: an hour with only a direction, or only a speed",
      _wn2.get(_wn_h0) == [None, 200.0] and _wn3.get(_wn_h0) == [7.0, None])



# (2026.11.55) after reading the recorder a few live hours give way to the whole day
_wn_j2 = [{"d": "2026-11-10", "e": 4.0, "t": 6.0, "w": 9.0, "wd": 100.0}]
_wn_hist2 = {str(_wn_start + i * 3600): [5.0, (270.0 if i >= 20 else None)] for i in range(24)}
heatpump.fill_wind_days(_wn_j2, _wn_hist2, _wn_tzz)
check("wind days: without renew a row's own wind stays", _wn_j2[0]["w"] == 9.0 and _wn_j2[0]["wd"] == 100.0)
heatpump.fill_wind_days(_wn_j2, _wn_hist2, _wn_tzz, renew=True)
check("wind days: renewed - the day's speed from the series; a direction of 4 hours only is dropped",
      _wn_j2[0]["w"] == 5.0 and "wd" not in _wn_j2[0])
from datetime import datetime as _wn_dt
def _wn_live(hours):
    rt = heatpump_runtime.HeatPumpRuntime()
    t = _wn_dt(2026, 11, 10, 23 - hours, 30, tzinfo=_wn_tzz)
    for _ in range(hours * 6):
        rt.sample(t, _wn_tzz, t_out=5.0, wind=6.0, wind_dir=250.0)
        t += _wn_td(minutes=10)
    rt.sample(_wn_dt(2026, 11, 11, 0, 5, tzinfo=_wn_tzz), _wn_tzz, t_out=5.0, wind=6.0, wind_dir=250.0)
    return next((r for r in rt.journal if r["d"] == "2026-11-10"), {})
_wn_r3, _wn_r13 = _wn_live(3), _wn_live(13)
check("live wind: a day with 3 hours of wind gets none in its row (nor a direction)",
      _wn_r3.get("d") == "2026-11-10" and "w" not in _wn_r3 and "wd" not in _wn_r3)
check("live wind: a day with 13 hours gets the wind and the direction", _wn_r13.get("w") == 6.0 and _wn_r13.get("wd") == 250.0)



# (2026.11.56) the forecast's wind speed from the wind sensor's own forecast list
_wf_day = _wn_date(2026, 11, 20)
_wf_h0 = heatpump.local_day_start(_wf_day, _wn_tzz)
_wf = heatpump.sensor_wind_forecast([{"datetime": _wn_dt.fromtimestamp(_wf_h0 + i * 3600, _wn_tzz).isoformat(), "wind_speed": 36.0}
                                     for i in range(14)] + [{"datetime": "x", "wind_speed": 1}, {"wind_speed": "?"}], 1 / 3.6, _wn_tzz)
check("wind forecast: a sensor's forecast list per hour in m/s (bad entries skipped)",
      len(_wf) == 14 and all(v == 10.0 for v in _wf.values()))
_wf_weather = {"2026-11-20": {"t": 6.0, "w": 2.0, "wd": 200.0}, "2026-11-21": {"t": 7.0, "w": 3.0, "wd": 210.0}}
_wf_hourly = [{"datetime": _wn_dt.fromtimestamp(_wf_h0 + i * 3600, _wn_tzz).isoformat(), "temperature": 6.0, "wind_speed": 7.2}
              for i in range(20)]
_wf_w, _wf_hr = heatpump.apply_wind_forecast(_wf_weather, _wf_hourly, _wf, _wn_tzz, 1 / 3.6)
check("wind forecast: the day with 12+ hours takes the sensor's mean, keeps its direction and temperature; another day unchanged",
      _wf_w["2026-11-20"] == {"t": 6.0, "w": 10.0, "wd": 200.0} and _wf_w["2026-11-21"] == _wf_weather["2026-11-21"])
check("wind forecast: hours the sensor has get its speed (in the weather entity's unit), the rest keep theirs; input not changed",
      abs(_wf_hr[0]["wind_speed"] - 36.0) < 1e-6 and _wf_hr[15]["wind_speed"] == 7.2 and _wf_hourly[0]["wind_speed"] == 7.2)
check("wind forecast: no sensor forecast -> the weather entity's as it was",
      heatpump.apply_wind_forecast(_wf_weather, _wf_hourly, {}, _wn_tzz, 1 / 3.6) == (_wf_weather, _wf_hourly))


# (2026.11.57) "full by" after the known prices: the reference price of the last week
_rf_ps = int(datetime(2026, 11, 18, tzinfo=ZoneInfo("Europe/Amsterdam")).timestamp())   # Wed 00:00
_rf_now = _rf_ps + 17 * 3600                                                            # Wed 17:00
_rf_end = _rf_ps + 192 * 900                                                            # Fri 00:00: the known prices end
_rf_dl = _rf_end + 7 * 3600                                                             # Fri 07:00
_rf_pr = [0.34] * 192
_rf_net = [0.0] * 80
_rf_z = lambda need, ref, dl=_rf_dl, pr=_rf_pr, now=_rf_now: evc.plan_full_by_ref(
    now, dl, need, _rf_net, now - now % 3600, pr, _rf_ps, 1, 13, 13, sun=False, sun_min_a=13, price_ref=ref)
_rf_a = _rf_z(8.75, 0.30)
check("full by after the known prices: no known quarter at or below the reference -> all of it waits, one window from the end of the known prices",
      _rf_a["windows"] == [[_rf_end, _rf_end + 12 * 900]] and _rf_a["wait_kwh"] == 8.75 and _rf_a["wait_from"] == _rf_end
      and _rf_a["grid_kwh"] == 8.75 and _rf_a["short_kwh"] == 0.0 and not _rf_a["tight"] and _rf_a["window_cost"][-1] is None
      and _rf_a["price_ref"] == 0.30 and _rf_a["ready_by"] == _rf_dl - 3600)
_rf_pr2 = list(_rf_pr)
for _i in range(104, 108):        # Thu 02:00-03:00 at 0.28
    _rf_pr2[_i] = 0.28
_rf_b = _rf_z(8.75, 0.30, pr=_rf_pr2)
check("full by after the known prices: the known quarters at or below the reference are used now, only the rest waits",
      _rf_b["windows"][0] == [_rf_ps + 104 * 900, _rf_ps + 108 * 900] and abs(_rf_b["wait_kwh"] - (8.75 - 4 * evc.power_kw(13, 1) / 4)) < 0.01
      and _rf_b["windows"][-1] == [_rf_end, _rf_end + 8 * 900] and abs(_rf_b["window_cost"][0] - 4 * evc.power_kw(13, 1) / 4 * 0.28) < 0.01)
_rf_plain = evc.plan_full_by(_rf_now, _rf_dl, 8.75, _rf_net, _rf_now, _rf_pr, _rf_ps, 1, 13, 13, sun=False, sun_min_a=13)
_rf_c = _rf_z(8.75, 0.40)
check("full by after the known prices: everything fits at or below the reference -> the cheapest known quarters, nothing waits",
      _rf_c["windows"] == _rf_plain["windows"] and _rf_c["wait_kwh"] == 0.0 and _rf_c["wait_from"] is None)
check("full by: without a reference price -> as before", _rf_z(8.75, None)["windows"] == _rf_plain["windows"])
_rf_dl_in = _rf_ps + 44 * 3600    # Thu 20:00: within the known prices
check("full by within the known prices -> the cheapest quarters as before, also with a low reference",
      _rf_z(8.75, 0.30, dl=_rf_dl_in)["windows"]
      == evc.plan_full_by(_rf_now, _rf_dl_in, 8.75, _rf_net, _rf_now, _rf_pr, _rf_ps, 1, 13, 13, sun=False, sun_min_a=13)["windows"])
_rf_dl_short = _rf_end + 2 * 3600    # Fri 02:00: only an hour of unknown prices before it's due
_rf_d = _rf_z(8.75, 0.30, dl=_rf_dl_short)
check("full by after the known prices: the rest doesn't fit in the unknown hours at the max -> the cheapest known quarters after all",
      _rf_d["wait_from"] is None and _rf_d["windows"]
      == evc.plan_full_by(_rf_now, _rf_dl_short, 8.75, _rf_net, _rf_now, _rf_pr, _rf_ps, 1, 13, 13, sun=False, sun_min_a=13)["windows"])
_rf_e = _rf_z(3.0, 0.30, now=_rf_end + 900)
check("full by: no known prices ahead any more (the next day's didn't come in) -> charging as before (right away)",
      _rf_e["wait_from"] is None and _rf_e["windows"] and _rf_e["windows"][0][0] == _rf_end + 900)
_rf_v = evc.plan_full_by_ref(_rf_now, _rf_dl, 10.0, _rf_net, _rf_now, _rf_pr, _rf_ps, 3, 6, 16, price_ref=0.30)
check("full by after the known prices, a current range: the waiting part at the plan's own (calm) current, in one window",
      _rf_v["current_a"] == 6 and _rf_v["windows"] == [[_rf_end, _rf_end + 10 * 900]] and _rf_v["wait_kwh"] == 10.0)
_rf_s = {"start": _rf_now, "deadline": _rf_dl, "kwh": 8.75}
_rf_p_old = evc.planned_full_by(_rf_s, _rf_now - 4 * 3600, _rf_now - 4 * 3600, 80, _rf_net, _rf_pr, _rf_ps, 1, 13, 13, sun=False, sun_min_a=13)
_rf_p_new = evc.planned_full_by(_rf_s, _rf_now - 4 * 3600, _rf_now - 4 * 3600, 80, _rf_net, _rf_pr, _rf_ps, 1, 13, 13, sun=False, sun_min_a=13,
                                price_ref=0.30)
check("planned full by after the known prices: without a reference the calm estimate from the start, with one planned as plugged in",
      _rf_p_old[2]["plan"]["estimate"] and not _rf_p_new[2]["plan"].get("estimate")
      and _rf_p_new[2]["plan"]["windows"] == [[_rf_end, _rf_end + 12 * 900]] and abs(sum(_rf_p_new[0]) - 8.75) < 0.01)
check("notification: the waiting part in words, the price with a decimal comma in Dutch",
      "wacht op de prijzen" in evn.t("nl", "plan_wait", deadline="vr 07:00", kwh="8.75", now="0", windows="", wait="8.75",
                                     ref=evn.price_text(0.3291, "nl"), start="vr 00:00")
      and evn.price_text(0.3291, "nl") == "€0,33" and evn.price_text(0.3291, "en") == "€0.33")


# 2026.11.61 (Timo): the floor sensor - the emission learned against the room and, apart, against the screed;
# the screed's is used once it fits and the sensor has a value, else the room's (floor control doesn't drop back
# to watching because the screed's doesn't fit); the minimum floor temperature is the measured floor then, watched
# every cycle (too cold below the minimum - 0.2 until the minimum + 0.2), and while the minimum asks for heat the
# too-warm limit is 2 degC (2.5 straight away)
_fm2 = fcm.fit_models(_slab_recs)
check("floor sensor: both fits learned - the room's as the model's own keys, the screed's apart",
      _fm2["ok"] and not _fm2["slab"] and _fm2["slab_fit"]["ok"] and abs(_fm2["slab_fit"]["u"] - 1.2) < 0.01)
_am = fcm.active_model(_fm2, 23.0)
check("floor sensor: the screed's emission in use when it fits and the sensor has a value",
      _am["slab"] and _am["ref"] == "slab" and abs(_am["u"] - 1.2) < 0.01 and _am["delta"] == _fm2["delta"]
      and "slab_fit" not in _am and "slab_fit" in _fm2)
_am = fcm.active_model(_fm2, None)
check("floor sensor: sensor without a value -> the room's emission (not the screed's U against the room)",
      not _am["slab"] and _am["ref"] == "room" and _am["u"] == _fm2["u"] and _am["ok"] and _am["ref_reason"] == "sensor_unavailable")
_fm3 = fcm.fit_models(_recs)
check("floor sensor: no sensor -> the room's, reason no_sensor",
      fcm.active_model(_fm3, None)["ref_reason"] == "no_sensor" and fcm.active_model(_fm3, None)["ok"])
_fm4 = fcm.fit_models(_recs[:40] + _slab_recs[40:])
check("floor sensor: too few hours with the sensor yet -> the room's, reason slab_learning",
      fcm.active_model(_fm4, 22.0)["ref"] == "room" and fcm.active_model(_fm4, 22.0)["ref_reason"] == "slab_learning")
_bad = [{**r, "p_th": r["p_th"] * (0.4 if i % 2 else 1.6)} for i, r in enumerate(_slab_recs)]
_fm5 = {**fcm.fit_models(_recs), "slab_fit": fcm.fit_models(_bad)["slab_fit"]}
_am5 = fcm.active_model(_fm5, 22.0)
check("floor sensor: the screed's doesn't fit -> the room's keeps floor control going (ok), reason slab_inaccurate",
      not _fm5["slab_fit"]["ok"] and _am5["ok"] and _am5["ref"] == "room" and _am5["ref_reason"] == "slab_inaccurate")
check("floor sensor: a model stored by an older version (no slab_fit) -> the room's",
      fcm.active_model({"u": 0.5, "ok": True, "delta": 4.0}, 22.0)["ref"] == "room")
check("floor sensor: screed -> room in series: 1/0.8 = 1/1.2 + 1/k -> k 2.4",
      fcm.slab_room_conductance({"u": 0.8, "ok": True, "slab_fit": {"u": 1.2, "ok": True}}) == 2.4)
check("floor sensor: ... until the screed's is learned the room's U; not ok -> None; close together -> the room's",
      fcm.slab_room_conductance({"u": 0.8, "ok": True, "slab_fit": {"u": 1.2, "ok": False}}) == 0.8
      and fcm.slab_room_conductance({"u": 0.8, "ok": False}) is None
      and fcm.slab_room_conductance({"u": 0.8, "ok": True, "slab_fit": {"u": 0.9, "ok": True}}) == 0.8
      and fcm.slab_room_conductance({"u": 0.8, "ok": True, "slab_fit": {"u": 0.97, "ok": True}}) == 4.0)
check("measured floor: too cold below the minimum - 0.2, stays so until the minimum + 0.2",
      not fcm.floor_cold(False, 22.85, 23.0) and fcm.floor_cold(False, 22.75, 23.0)
      and fcm.floor_cold(True, 23.15, 23.0) and not fcm.floor_cold(True, 23.25, 23.0))
check("measured floor: no reading or no minimum -> not cold",
      not fcm.floor_cold(True, None, 23.0) and not fcm.floor_cold(False, 18.0, 0.0) and not fcm.floor_cold(False, 18.0, None))

def _cs_run(minutes, st, plan, room, target, **kw):
    out = None
    for m in range(0, minutes, 5):
        out = fcm.control_step(st, 1_800_000_000 + m * 60 + st.get("_t0", 0), plan, (out or {}).get("p_target", 0.0),
                               room, target, 3.25, 4.2, **kw)
    return out
_st = {"on": False, "since": 1_800_000_000 - 3600, "debt": 0.0}
_o = _cs_run(10, _st, 0.0, 21.5, 21.0, floor_cold=True, min_band=True)
check("measured floor: too cold -> heat demand on without heat owed (plan 0), reason floor_cold, at least p_min",
      _o["on"] and _st["on"] and _o["p_target"] >= 3.25 and fcm.control_step(
          dict(_st), 1_800_000_000 + 700, 0.0, 3.25, 21.5, 21.0, 3.25, 4.2, floor_cold=True, min_band=True)["on"])
_st = {"on": True, "since": 1_800_000_000 - 3600, "debt": -1.0}
_o = fcm.control_step(_st, 1_800_000_000, 0.0, 3.25, 21.5, 21.0, 3.25, 4.2, floor_cold=True, min_band=True)
check("measured floor: running past the minimum run, nothing owed - stays on while the floor is too cold",
      _o["on"] and _o["reason"] == "floor_cold")
_st = {"on": True, "since": 1_800_000_000 - 3600, "debt": -1.0}
_o = fcm.control_step(_st, 1_800_000_000, 0.0, 3.25, 21.5, 21.0, 3.25, 4.2, floor_cold=False, min_band=False)
check("measured floor: ... and off ('delivered') once it's warm enough again", not _o["on"] and _o["reason"] == "delivered")
_st = {"on": False, "since": 1_800_000_000 - 3600, "debt": 0.0}
check("comfort: room 1.5 too warm - without the minimum no start, with it (floor too cold) a start",
      not fcm.control_step(dict(_st), 1_800_000_000, 0.0, 0.0, 22.5, 21.0, 3.25, 4.2, floor_cold=True)["on"]
      and fcm.control_step(dict(_st), 1_800_000_000, 0.0, 0.0, 22.5, 21.0, 3.25, 4.2, floor_cold=True, min_band=True)["on"])
_st = {"on": True, "since": 1_800_000_000 - 3600, "debt": 1.0}
check("comfort: with the minimum asking for heat off at 2.0 too warm after the minimum run, not at 1.5",
      fcm.control_step(dict(_st), 1_800_000_000, 1.0, 3.25, 22.5, 21.0, 3.25, 4.2, min_band=True)["on"]
      and not fcm.control_step(dict(_st), 1_800_000_000, 1.0, 3.25, 23.0, 21.0, 3.25, 4.2, min_band=True)["on"])
_st = {"on": True, "since": 1_800_000_000 - 600, "debt": 1.0}
check("comfort: ... 2.5 too warm straight away (within the minimum run); without the minimum 1.5",
      not fcm.control_step(dict(_st), 1_800_000_000, 1.0, 3.25, 23.5, 21.0, 3.25, 4.2, min_band=True)["on"]
      and fcm.control_step(dict(_st), 1_800_000_000, 1.0, 3.25, 23.4, 21.0, 3.25, 4.2, min_band=True)["on"]
      and not fcm.control_step(dict(_st), 1_800_000_000, 1.0, 3.25, 22.5, 21.0, 3.25, 4.2)["on"])
_st = {"on": False, "since": 1_800_000_000 - 3600, "debt": 0.0}
check("comfort: the too-cold side unchanged with the minimum (1.0 / 1.5)",
      fcm.control_step(dict(_st), 1_800_000_000, 0.0, 0.0, 19.9, 21.0, 3.25, 4.2, min_band=True)["reason"] == "too_cold")
_rt61 = heatpump_runtime.HeatPumpRuntime()
_rt61.floor_min = {"t": 23.0, "k": 0.4, "measured": True}
check("min floor: the forecast keeps the minimum's heat, the switching plan (with_min False) leaves it out",
      _rt61.with_floor_min(_mf_house, _mf_in[:2], [21.0, 21.0], None)["q_min"] == [0.8, 0.8])

# 2026.11.63: floor control "full" with a minimum floor temperature - the self-check plays the
# hours ESS Manager switched with the minimum's heat (kept per hour) and tests the heat above it.
# Up to then the hours were played without it (no heat with the room above the wanted
# temperature) and, with the minimum giving most of the heat, the flat usual pattern was as
# good as any model: back from "full" within days, after a few weeks for good
_mf_days = 22
_mf_first = _fz_days_th + _fz_days_ess
_mf_U = 0.45
_mf_ess_min = {}
for _i in range(len(_fz_tout), (_mf_first + _mf_days) * 24 + 48):
    _fz_tout.append(4 + 4 * _tmath.sin(_i // 24 * 0.5) + 3 * _tmath.sin((datetime.fromtimestamp(_fz_start + _i * 3600, _tzA).hour - 9) / 24 * 2 * _tmath.pi)
                    + _fz_rnd.gauss(0, 0.5))
    _fz_sp.append(21.0 if 7 <= datetime.fromtimestamp(_fz_start + _i * 3600, _tzA).hour < 22 else 19.5)
_mf_avg = sum(_fz["heat"][h] * _fz["cop"][h] for h in _fz["ess"]) / len(_fz["ess"])
_mf_tmin = round(21.0 + 0.7 * _mf_avg / _mf_U, 1)      # the floor at its minimum: ~70 % of the heat


def _mf_run(first_day, n_days, plan_model, state, copm):
    """The thermostat house on with floor control full and the minimum floor temperature
    in its plan (as with_floor_min), switching via control_step."""
    t, hist, th_on, ctl = state["t"], state["hist"], state["th_on"], state["ctl"]
    for i in range(first_day * 24, (first_day + n_days) * 24):
        h = _fz_start + i * 3600
        tout, sp = _fz_tout[i], _fz_sp[i]
        prev = sum(_fz_w[j] * hist[-j] for j in range(1, 36))
        c = 3.5 + 0.08 * tout
        q_th = floor_control.min_floor_heat({"u": _mf_U}, _mf_tmin, _fz_sp[i:i + 24])
        pm = {**plan_model, "q_min": q_th if plan_model.get("thermal") else
              [q / _hh.cop_at(copm, _fz_tout[i + k]) for k, q in enumerate(q_th)]}
        _qh = [_fz["heat"][_fz_start + (i - k) * 3600] for k in range(35, 0, -1)]
        _, _q = _hh.simulate(pm, t, [(_fz_tout[i + k], None, None) for k in range(24)], _fz_sp[i:i + 24], _qh, copm)
        plan = (_q[0] if _q else 0.0) * _hh.cop_at(copm, tout)
        qsum = tsum = ons = 0.0
        for qi in range(4):
            ts = h + qi * 900
            sens = round(t + _fz_noise.gauss(0, 0.02), 1)
            if qi == 0 and datetime.fromtimestamp(h, _tzA).hour in (7, 22):
                _fz["rows"].append((ts - 60, "heat", th_on, sens, sp))
            _fz["rows"].append((ts, "heat", th_on, sens, sp))
            if th_on and sens >= sp + 0.1:
                th_on = False
                _fz["rows"].append((ts + 1, "heat", False, sens, sp))
            elif not th_on and sens <= sp - 0.2:
                th_on = True
                _fz["rows"].append((ts + 1, "heat", True, sens, sp))
            p_full = 9.0 * (1 + 0.03 * (5 - tout) / 5)
            pump = False
            for sub in range(3):
                pump = floor_control.control_step(ctl, ts + sub * 300, plan, p_full if ctl["on"] else 0.0, sens, sp,
                                                  p_full, p_full, min_band=_mf_tmin > sp)["on"]
            qq = p_full if pump else 0.0
            t += (0.03 - 0.02 * (t - tout) + 0.12 * (_fz_w[0] * qq + prev)) / 4 + _fz_noise.gauss(0, 0.005)
            qsum += qq
            tsum += t
            ons += 900 if th_on else 0
        _fz["ind"][h], _fz["out"][h] = round(tsum / 4, 2), round(tout, 2)
        _fz["heat"][h], _fz["cop"][h] = round(qsum / 4 / c, 3), round(c, 2)
        _fz["sp"][h], _fz["on"][h] = sp, int(ons)
        _fz["ess"][h] = 3600
        _mf_ess_min[h] = round(q_th[0], 3)
        hist = (hist + [qsum / 4])[-35:]
    state.update(t=t, hist=hist, th_on=th_on)


def _mf_learn(day, with_min=True):
    end = _fz_start + day * 86400
    today = datetime.fromtimestamp(end, _tzA).date()
    th = thermostat.learn(thermostat.switch_events(_fz["rows"]), end)
    return _hh.learn(_fz["ind"], _fz["out"], _fz["heat"], None, None, None, _fz["cop"], _tzA, today, _fz_prof, _fz_shape(end),
                     thermo=th, on_s=dict(_fz["on"]), setpoint=dict(_fz["sp"]), ess_s=dict(_fz["ess"]),
                     ess_min=dict(_mf_ess_min) if with_min else None)


_mf_plan = _hh.without_thermostat(_fz_r1["model"])
_mf_run(_mf_first, 2, _mf_plan, _fz_state, _fz_r1["cop"])
_mf_r2 = _mf_learn(_mf_first + 2)
_mf_r2n = _mf_learn(_mf_first + 2, with_min=False)
check("minimum floor temperature: after 2 days the self-check passes with the minimum's heat in the hours ESS switched",
      _mf_r2["review"]["passed"] and _mf_r2["review"]["per_day"][0]["min_kwh"] > 0)
check("minimum floor temperature: played without it (as up to 2026.11.62) the newest days score clearly worse",
      _mf_r2n["review"]["per_day"][0]["error_kwh"] > _mf_r2["review"]["per_day"][0]["error_kwh"])
_mf_run(_mf_first + 2, _mf_days - 2, _hh.without_thermostat(_mf_r2["model"]), _fz_state, _fz_r1["cop"])
_mf_end = _mf_first + _mf_days
_mf_r = _mf_learn(_mf_end)
_mf_rn = _mf_learn(_mf_end, with_min=False)
_mf_share = sum(_mf_ess_min.get(h, 0) for h in range(_fz_start + (_mf_end - 7) * 86400, _fz_start + _mf_end * 86400, 3600)) / \
    sum(_fz["heat"][h] * _fz["cop"][h] for h in range(_fz_start + (_mf_end - 7) * 86400, _fz_start + _mf_end * 86400, 3600))
print(f"  (minimum {_mf_tmin} degC: {_mf_share:.0%} of the heat; above it {_mf_r['review']['hour_error_kwh']} "
      f"vs pattern {_mf_r['review']['pattern_error_kwh']}; without it {_mf_rn['review']['hour_error_kwh']} vs {_mf_rn['review']['pattern_error_kwh']})")
check(f"minimum floor temperature: {_mf_days} days full with the minimum giving most of the heat - still passes (stays in full)",
      _mf_share > 0.6 and _mf_r["review"]["passed"] and not ((_mf_r["review"].get("recent") or {}).get("drift")))
check("minimum floor temperature: without the minimum's heat per hour the self-check turns the right model down",
      not _mf_rn["review"]["passed"])
for _mf_name, _mf_key, _mf_f in (("heat loss x1.5", "k", 1.5), ("heat loss x0.6", "k", 0.6), ("heat effect x0.7", "g", 0.7)):
    def _mf_bad(*a, _k=_mf_key, _f=_mf_f, **kw):
        m = _fz_fit(*a, **kw)
        return {**m, _k: m[_k] * _f} if m else m
    _hh.fit_house = _mf_bad
    try:
        _mf_rb = _mf_learn(_mf_end)
    finally:
        _hh.fit_house = _fz_fit
    check(f"minimum floor temperature: a wrong model ({_mf_name}) still doesn't pass", not _mf_rb["review"]["passed"])
# a day all minimum isn't a test day; the minimum counts only in the hours ESS Manager switched
_mf_day = {"q": [1.0] * 24, "inputs": [(5.0, None, None)] * 24, "ess": [True] * 12 + [False] * 12, "ess_min": [3.5] * 24}
_mf_el = _hh._min_el(_mf_day, {"c0": 3.0, "c1": 0.1})
check("minimum as electricity: heat / COP in the hours ESS switched, 0 in the others",
      abs(_mf_el[0] - 1.0) < 1e-9 and _mf_el[12:] == [0.0] * 12 and _hh._min_el({"q": [1.0] * 3, "inputs": []}, None) == [0.0] * 3)
_mf_mod = {"thermal": True, "k": 1}
check("the self-check's block model: q_min only in hours ESS switched with a minimum, else the model itself",
      _hh._with_ess_min(_mf_mod, None, _mf_day, 10, 14)["q_min"] == [3.5, 3.5, 0.0, 0.0]
      and _hh._with_ess_min(_mf_mod, None, _mf_day, 12, 18) is _mf_mod
      and _hh._with_ess_min(_mf_mod, None, {"q": [1.0] * 24, "ess": [True] * 24}, 0, 6) is _mf_mod)
floor_control.START_DEBT_RUNS = _fz_start_runs
# the runtime: the minimum's heat per ESS hour (the hour's highest), kept and stored; read back once for older hours
_mf_rt = heatpump_runtime.HeatPumpRuntime()
_mf_h = 1794441600
_mf_rt.thermo["ess"] = {str(_mf_h - 3600): 3600}
_mf_rt.note_ess(_mf_h + 60, True, 0.5)
_mf_rt.note_ess(_mf_h + 120, True, 0.7)
_mf_rt.note_ess(_mf_h + 180, True, 0.6)
_mf_rt.note_ess(_mf_h + 3660, True)
_mf_rt.note_ess(_mf_h + 3720, False, 0.9)
check("runtime: the minimum's heat per ESS hour - the hour's highest, 0 without, nothing while ESS doesn't switch",
      _mf_rt.thermostat_series("ess_min") == {_mf_h: 0.7, _mf_h + 3600: 0.0}
      and _mf_rt.ess_hours_without_min() == [_mf_h - 3600])
_mf_rt.set_ess_min({_mf_h - 3600: 0.68, _mf_h: 9.9})
_mf_rt2 = heatpump_runtime.HeatPumpRuntime()
_mf_rt2.restore(_mf_rt.as_store())
check("runtime: the hours from before read back once - kept hours untouched, marked as read, stored and restored",
      _mf_rt2.thermostat_series("ess_min") == {_mf_h - 3600: 0.68, _mf_h: 0.7, _mf_h + 3600: 0.0}
      and _mf_rt2.thermo.get("ess_min_read") is True and _mf_rt2.ess_hours_without_min() == []
      and heatpump_runtime.HeatPumpRuntime().thermo.get("ess_min") == {})

# 2026.11.65: a full-charge session whose cheapest charge runs up to the
# last known price - its taper quarters used to lie past the prices and the
# whole cycle stopped on a missing charge rate (IndexError)
_ft_prices = [0.30] * 186 + [0.10] * 6
_ft_rates = [1.75] * 192
_ft_session = plans._full_session_window(_ft_prices, _ft_rates, [0.5] * 72, 0, 0, 192, 10.0, 1.0, 12,
                                         plans.FULL_TAPER_UNITS)
check("full charge: a session up to the last known price ends there (no taper quarters past the prices)",
      _ft_session == (186, 6))
try:
    _ft_plan = plans.compute_full_charge_plan(
        prev=None, cur_unit=0, now=now_top_of_hour, interval_days=28.0, time_since_days=30.0,
        soc_now_percent=66.0, max_hold_minutes=180.0, voltage_diff=None, battery_now_kwh=20.0,
        high_threshold_kwh=30.0, usage=[0.5] * 120, charge_speed_kw=7.0, all_price=_ft_prices,
        battery_forecast=[20.0] * 48, battery_voltage=None, target_voltage=55.2,
        charge_rates=_ft_rates, min_charge_units=1,
    )
    _ft_ok = _ft_plan.get("start_unit") is not None and _ft_plan.get("end_unit", 999) <= 192
except IndexError as _ft_err:
    _ft_plan, _ft_ok = repr(_ft_err), False
check("full charge: the plan with its cheapest session at the end of the prices is made (no IndexError)", _ft_ok)

# -- 2026.11.66: a charge planned while the battery ran low is finished ------
# without the reference: the first block lifting the forecast above the
# threshold no longer brings it back halfway through the night
_fh_t0 = 1_000_000.0
_fh_blocks = [(_fh_t0, _fh_t0 + 2700), (_fh_t0 + 3600, _fh_t0 + 8100),
              (_fh_t0 + 11700, _fh_t0 + 14400), (_fh_t0 + 23 * 3600, _fh_t0 + 24 * 3600)]
_fh = price_reference.next_fill_hold("empty_soon", None, _fh_t0, _fh_blocks)
check("fill hold: starts with empty_soon and a planned charge, up to the end of its last block within 12 hours",
      _fh == _fh_t0 + 14400)
check("fill hold: no charge planned -> no hold",
      price_reference.next_fill_hold("empty_soon", None, _fh_t0, []) is None)
check("fill hold: after the first block the reason is fill_plan, not active",
      price_reference.fill_reason("active", _fh, _fh_t0 + 3000) == "fill_plan"
      and price_reference.next_fill_hold("active", _fh, _fh_t0 + 3000, _fh_blocks[1:]) == _fh)
check("fill hold: empty_soon again keeps the same end (not pushed on)",
      price_reference.next_fill_hold("empty_soon", _fh, _fh_t0 + 3200, _fh_blocks[1:]) == _fh)
check("fill hold: ends when no block starts before its end any more",
      price_reference.next_fill_hold("active", _fh, _fh_t0 + 9000, [(_fh_t0 + 23 * 3600, _fh_t0 + 24 * 3600)]) is None)
check("fill hold: ends at its end time (a later, dearer charge is held back again)",
      price_reference.fill_reason("active", _fh, _fh + 1) == "active"
      and price_reference.next_fill_hold("active", _fh, _fh + 1, _fh_blocks) is None)
check("fill hold: ends without a reference, not when new prices come in",
      price_reference.next_fill_hold("too_few_days", _fh, _fh_t0 + 3000, _fh_blocks) is None
      and price_reference.next_fill_hold("active", _fh, _fh_t0 + 3000, _fh_blocks) == _fh)
check("fill hold: other reasons are left as they are",
      price_reference.fill_reason("prices_late", _fh, _fh_t0 + 3000) == "prices_late"
      and price_reference.fill_reason("active", None, _fh_t0) == "active")


# 2026.11.67: the house's own hourly data for the diagnostics - columns per slot
house_data = _load("house_data")
_hd = house_data.pack({"a": {7200: 1.23456, 3600: 2, 99999: 5, "10800": None}, "b": {}, "c": None, "d": {"x": 1, 0: float("nan")}},
                      0, 4 * 3600)
check("house data: columns per hour, rounded, out-of-range and empty left out",
      _hd["start"] == 0 and _hd["n"] == 4 and _hd["series"] == {"a": [None, 2.0, 1.235, None]}
      and _hd["missing"] == ["b", "c", "d"])
_hd5 = house_data.pack({"m": {610: 20.0, 900: 20.5}}, 601, 1500, step=300, digits=2)
check("house data: 5-minute slots from the slot the start falls in",
      _hd5["start"] == 600 and _hd5["n"] == 3 and _hd5["series"]["m"] == [20.0, 20.5, None])
check("house data: every floor record as a row",
      house_data.floor_rows([{"h": 1, "run_s": 0}, {"h": 2, "th_kwh": 1.0}], ("h", "run_s"))
      == {"keys": ["h", "run_s"], "rows": [[1, 0], [2, None]]})


# 2026.11.70: floor control's own model of the floor and the room (house_rc)
house_rc = _load("house_rc")
_rc_true = [20.0, 6.0, 2.0, 0.066, 0.6, 0.05, 2.0]
_rc_rnd = _rnd.Random(3)
_rc_t0 = int(datetime(2026, 10, 1, tzinfo=_tzA).timestamp())
_rc_in, _rc_out, _rc_q, _rc_sun = {}, {}, {}, {}
_rc_tf, _rc_tr, _rc_on, _rc_sf = 22.0, 21.0, False, 0.0
for _i in range(60 * 24):
    _h = _rc_t0 + _i * 3600
    _hr = datetime.fromtimestamp(_h, _tzA).hour
    _to = 6 + 4 * _tmath.sin(_i / 24 * 0.4) + 3 * _tmath.sin((_hr - 9) / 24 * 2 * _tmath.pi)
    _sun = max(0.0, _tmath.sin((_hr - 8) / 8.5 * _tmath.pi)) * (2.0 + 1.5 * _tmath.sin(_i / 24 * 1.3)) if 8 <= _hr <= 16 else 0.0
    _rc_sf = _tmath.exp(-1 / 2.0) * _rc_sf + (1 - _tmath.exp(-1 / 2.0)) * _sun
    # a thermostat on the room (20.8 on, 21.2 off), 3.5 kW while on
    if _rc_on and _rc_tr >= 21.2:
        _rc_on = False
    elif not _rc_on and _rc_tr <= 20.8:
        _rc_on = True
    _q = 3.5 if _rc_on else 0.0
    _tf2, _tr2 = house_rc._step(_rc_true, _rc_tf, _rc_tr, _q, _to, _rc_sf)
    _rc_in[_h] = round((_rc_tr + _tr2) / 2 + _rc_rnd.gauss(0, 0.03), 2)
    _rc_out[_h], _rc_q[_h], _rc_sun[_h] = round(_to, 2), _q, round(_sun, 3)
    _rc_tf, _rc_tr = _tf2, _tr2
_rc_end = _rc_t0 + 60 * 24 * 3600
_rc = house_rc.fit(_rc_in, _rc_out, _rc_q, _rc_sun, None, _rc_end)
_rcp = _rc.get("params") or {}
check("floor-room model: a known house learned back (losses, floor, sun), checked on its last 7 days",
      _rc["ok"] and _rc["check"]["mae_6h_c"] < 0.08 and abs(_rcp["Ua"] - 0.066) < 0.01
      and abs(_rcp["Uf"] - 2.0) < 0.6 and abs(_rcp["ks"] - 0.6) < 0.15 and _rc["n"] >= 150)
check("floor-room model: too few hours -> not used",
      house_rc.fit({h: v for h, v in _rc_in.items() if h >= _rc_end - 5 * 86400}, _rc_out, _rc_q, _rc_sun, None,
                   _rc_end)["reason"] == "too_few_hours")
_rcl = house_rc.params_of(_rc)
_st0 = {"tf": 22.0, "tr": 21.0, "sun_f": 0.0}
_cold = [2.0] * 30
_pl = house_rc.plan(_rcl, _st0, _cold, [0.0] * 30, [21.0] * 30, [False] * 30, [0.0] * 30, 4.0)
check("plan: the heat within 0..max, the room held near the wanted temperature",
      _pl and all(0.0 <= q <= 4.0 + 1e-9 for q in _pl["q"]) and all(abs(t - 21.0) < 0.15 for t in _pl["temps"][6:]))
_sunny = [0.0] * 6 + [3.0] * 6 + [0.0] * 18
_pls = house_rc.plan(_rcl, _st0, _cold, _sunny, [21.0] * 30, [False] * 30, [0.0] * 30, 4.0)
_sf_c = []
_acc = 0.0
for _v in _sunny:
    _acc = _tmath.exp(-1 / _rcl[6]) * _acc + (1 - _tmath.exp(-1 / _rcl[6])) * _v
    _sf_c.append(_acc)
_as_without, _, _ = house_rc.run(_rcl, 22.0, 21.0, _pl["q"], _cold, _sf_c)
check("plan: sun coming - less heat in the hours before it, the room's peak lower than heating on as without sun",
      sum(_pls["q"][:12]) < sum(_pl["q"][:12]) - 1.0 and max(_pls["temps"]) < max(_as_without) - 0.1)
_nt = [21.0] * 2 + [20.0] * 7 + [21.0] * 21
_pln = house_rc.plan(_rcl, _st0, _cold, [0.0] * 30, _nt, [t < 21.0 for t in _nt], [0.0] * 30, 4.0)
check("plan: a night setback - less heat in the night, the room back by the morning",
      sum(_pln["q"][:9]) < sum(_pl["q"][:9]) and abs(_pln["temps"][12] - 21.0) < 0.3)
check("plan: a lower bound per hour is kept",
      house_rc.plan(_rcl, _st0, [12.0] * 30, [0.0] * 30, [21.0] * 30, [False] * 30, [1.0] * 30, 4.0)["q"][0] >= 1.0 - 1e-9)
_ob = None
for _k in range(120):
    _ob = house_rc.observe(_rcl, _ob, 60.0, 1.0, 5.0, 0.0, 20.5)
check("observer: follows the measured room, the floor somewhere above it",
      abs(_ob["tr"] - 20.5) < 0.1 and _ob["tf"] > _ob["tr"])
_obw = _obm = {"tf": 22.5, "tr": 21.3, "sun_f": 0.0}
for _k in range(180):
    _obw = house_rc.observe(_rcl, _obw, 60.0, 0.0, 5.0, 0.0, 20.7)
    _obm = house_rc.observe(_rcl, _obm, 60.0, 0.0, 5.0, 0.0, None)
check("observer: a floor the model sees too warm (room measured colder) is brought down within hours",
      house_rc.OBS_FLOOR >= 0.1 and _obm["tf"] - _obw["tf"] > 0.8 and abs(_obw["tr"] - 20.7) < 0.1)
check("target correction: half the day's error off, at most 0.05 a day (2026.12.11) and 0.3 in all",
      house_rc.next_offset(0.0, 0.06) == -0.03 and house_rc.next_offset(0.0, 0.2) == -0.05
      and house_rc.next_offset(-0.27, 0.4) == -0.3 and house_rc.next_offset(0.0, -0.5) == 0.05
      and house_rc.next_offset(0.1, None) == 0.1)
_o = 0.0
for _ in range(6):
    _o = house_rc.next_offset(_o, 0.2 + _o)       # an error that stays: the room follows the correction
check("target correction: an error of 0.2 that stays is taken off within a few days", abs(0.2 + _o) < 0.03)
# the return setpoint while running (measured on a Qube: it stops once the return is above it)
check("return setpoint follows the return: never below it plus the margin, on the step, within limits",
      fcm.follow_return(26.0, 27.4, 0.0, 0.5, 20.0, 29.0) == 27.5 and fcm.follow_return(28.5, 27.4, 0.0, 0.5, 20.0, 29.0) == 28.5
      and fcm.follow_return(26.0, 27.4, 0.5, 0.5, 20.0, 29.0) == 28.0 and fcm.follow_return(26.0, 29.6, 0.0, 0.5, 20.0, 29.0) == 29.0
      and fcm.follow_return(26.0, None, 0.0, 0.5, 20.0, 29.0) == 26.0)
check("stopped by itself: was running, not now, heat demand on, not hot water",
      fcm.short_cycle(True, False, True, "standby", "ch") and not fcm.short_cycle(True, False, False, "standby", "ch")
      and not fcm.short_cycle(True, False, True, "heating_dhw", "dhw") and not fcm.short_cycle(False, False, True, None, None))
check("margin: a step up after a stop by itself (at most 2), half a step back after a clean run",
      fcm.next_margin(0.0, True, 0.5) == 0.5 and fcm.next_margin(2.0, True, 0.5) == 2.0
      and fcm.next_margin(0.5, False, 0.5) == 0.25 and fcm.next_margin(0.0, False, 0.5) == 0.0)
_cb, _trip = fcm.comfort_watch({}, 1000.0, 20.2, 21.0)
_cb, _trip2 = fcm.comfort_watch(_cb, 1000.0 + 2 * 3600, 20.2, 21.0)
_cw, _trip3 = fcm.comfort_watch({}, 0.0, 21.5, 21.0)
check("safety net: too cold for 2 hours (0.7 under) trips, sun-warm 0.5 over doesn't",
      _trip is None and _trip2 == "cold" and _trip3 is None and _cw["warm"] is None)


# 2026.11.73: the room below the comfort band - a run starts as soon as heat is owed
_stl = {"on": False, "since": 1_800_000_000.0 - 3600, "debt": 0.3, "last": 1_800_000_000.0 - 60, "hour": int(1_800_000_000 // 3600)}
_rl = fcm.control_step(dict(_stl), 1_800_000_000.0, 1.0, 0.0, 20.7, 21.0, 3.0, 4.0)
_rn = fcm.control_step(dict(_stl), 1_800_000_000.0, 1.0, 0.0, 20.9, 21.0, 3.0, 4.0)
_r0 = fcm.control_step({**_stl, "debt": 0.0}, 1_800_000_000.0, 0.0, 0.0, 20.7, 21.0, 3.0, 4.0)
check("floor: room under the band (20.7 for 21.0) -> starts with a little owed; in the band it waits for a run's worth; nothing owed -> no start",
      _rl["on"] and _rl["reason"] == "heat_owed_low_room" and not _rn["on"] and not _r0["on"])

# 2026.11.76: every floor control reason has a text on the card (en + nl), the
# floor tab shows the room and the model, the indoor tab the floor-and-room model
import re as _re_fl
_fl_reasons = set(_re_fl.findall(r'reason = (?:True|False), "([a-z_]+)"', open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "custom_components", "ess_manager", "floor_control.py"), encoding="utf-8").read()))
_fl_reasons |= {"idle", "running"}
check("floor card: a text for every floor control reason, in both languages",
      _fl_reasons and all(_tpl.count("fl_r_" + r + ":") >= 2 for r in _fl_reasons))
check("floor card: room chart with the comfort band, model tiles; indoor tab with the floor-and-room model",
      "fl_room_exp" in _tpl and "fl_rc_t" in _tpl and "fl_runs_t" in _tpl and "rcOn" in _tpl
      and 'hp.forecast_source.kind === "floor_plan"' in _tpl)

# ---------------------------------------------------------------------------
# 2026.12.1: the spike plan's forecast and sale. The forecast with the plan
# follows the battery: the charge stops at the target (past it the grid feeds
# the house), the house uses the battery after the charge, the sale comes off
# what's really left. The sale is sized down to the Spike minimum SOC (plus
# what the house uses until buying back pays), nothing is forced, and a sale
# the low charge plan would buy back dearer first is dropped.
# ---------------------------------------------------------------------------
_lv = plans.spike_levels([10.0, 9.0, 8.0, 7.0, 6.0, 5.0, 4.0, 3.0], 0, 0, 8, 3.0, 15.0)
check("spike levels: the charge stops at the target (15), not raw + all the charge",
      max(_lv) <= 15.0 + 1e-9 and _lv[0] == 15.0 and _lv[1] == 15.0)
check("spike levels: after the charge the battery runs down with the house (raw's slope)",
      abs((_lv[2] - _lv[3]) - 1.0) < 1e-9 and abs(_lv[7] - 9.0) < 1e-9)
_lv2 = plans.spike_levels([10.0, 9.0, 8.0, 7.0, 6.0, 5.0], 0, 0, 4, 3.0, 15.0, sale_unit=12, sale_kwh=2.0)
check("spike levels: the sale comes off the real level (13 - 2 = 11 at hour 3, from 13 at hour 2... )",
      abs(_lv2[2] - 13.0) < 1e-9 and abs(_lv2[3] - 10.0) < 1e-9)
_cmp = plans.compose_forecast_with_spike(
    [10.0, 9.0, 8.0, 7.0, 6.0, 5.0],
    {"active": True, "charge_start_unit": 0, "charge_end_unit": 4, "effective_charge_per_unit": 3.0,
     "charge_needed_kwh": 12.0, "charge_target_level_kwh": 15.0, "discharge_start_unit": 12, "discharge_target_kwh": 2.0},
    cur_unit=0, now=now_top_of_hour, cap=30.0)
check("spike forecast: no jump up after the sale (was the target minus the sale)", _cmp[3] < _cmp[2])

_skw2 = dict(usage=[0.0] * 40, low_threshold_kwh=9.0, upper_limit_kwh=30.0, high_threshold_kwh=33.0,
             spike_margin=0.10, charge_speed_kw=7.0, spike_discharge_speed_kw=15.0, neg_plan={"active": False},
             minimum_charge_target_kwh=2.0)
_pk = [0.10] * 30 + [0.80] * 4 + [0.10] * 62
_sp_hi = plans.compute_spike_plan(None, cur_unit=0, all_price=_pk, battery_forecast=[25.0] * 30,
                                  spike_floor_kwh=4.5, **_skw2)
check("spike sale: sized down to the spike floor (30 at the peak - 4.5 = 25.5 wanted)",
      _sp_hi["active"] and abs(_sp_hi["discharge_desired_kwh"] - 25.5) < 1e-6
      and 0 < _sp_hi["discharge_target_kwh"] <= 25.5 + 1e-6 and _sp_hi["floor_kwh"] == 4.5)
_sp_30 = plans.compute_spike_plan(None, cur_unit=0, all_price=_pk, battery_forecast=[25.0] * 30,
                                  spike_floor_kwh=22.0, **_skw2)
check("spike sale: a higher spike floor sells less (30 - 22 = 8)", abs(_sp_30["discharge_desired_kwh"] - 8.0) < 1e-6)
check("spike sale: without a spike floor the low threshold counts (30 - 9 = 21)",
      abs(plans.compute_spike_plan(None, cur_unit=0, all_price=_pk, battery_forecast=[25.0] * 30,
                                   **_skw2)["discharge_desired_kwh"] - 21.0) < 1e-6)
_sp_small = plans.compute_spike_plan(None, cur_unit=0, all_price=_pk, battery_forecast=[25.0] * 30,
                                     spike_floor_kwh=29.5, **_skw2)
check("spike sale: less than 1 kWh to sell = no sale at all (no forced quarter)",
      _sp_small["active"] and _sp_small["discharge_target_kwh"] == 0
      and _sp_small["discharge_start_unit"] == _sp_small["discharge_end_unit"])
# the house uses 1 kWh an hour after the peak; buying back pays only from unit 46 (4 hours on)
_fc_down = [25.0] * 8 + [25.0 - i for i in range(1, 23)]
_pk2 = [0.10] * 30 + [0.80] * 4 + [0.75] * 12 + [0.10] * 50
_sp_dec = plans.compute_spike_plan(None, cur_unit=0, all_price=_pk2, battery_forecast=_fc_down,
                                   spike_floor_kwh=4.5, min_block_units=2, **_skw2)
check("spike sale: the house's use until buying back pays comes off (first paying 2-quarter run ends at unit 48)",
      _sp_dec["recharge_from_unit"] == 48 and _sp_dec["discharge_desired_kwh"] < 25.5 - 3.0)
check("spike plan: the charge into the battery is what fits (30 - 25 = 5), not more",
      _sp_hi["charge_battery_kwh"] <= 5.0 + 1e-9)

_sale = {"active": True, "discharge_start_unit": 30, "discharge_end_unit": 32, "discharge_target_kwh": 5.0,
         "day_max_price": 0.80, "high_price_unit": 30, "charge_start_unit": 0, "charge_end_unit": 4}
_buy = [0.10] * 10 + [0.75] * 20 + [0.80] * 4 + [0.10] * 62
_lowdear = {"active": True, "blocks": [{"start_unit": 12, "end_unit": 15}], "grid_units": []}
check("spike guard: the low plan buying at 0.75 before the sale (> (0.80 - 0.10) x 0.9) drops the sale",
      plans.spike_sale_bought_back_dear(_sale, _lowdear, _buy, 0, 0.9, 0.10) is True)
check("spike guard: buying back cheap before the sale is fine",
      plans.spike_sale_bought_back_dear(_sale, {"active": True, "blocks": [{"start_unit": 2, "end_unit": 5}]},
                                        _buy, 0, 0.9, 0.10) is False)
check("spike guard: a charge after the sale doesn't count",
      plans.spike_sale_bought_back_dear(_sale, {"active": True, "blocks": [{"start_unit": 40, "end_unit": 44}]},
                                        [0.90] * 96, 0, 0.9, 0.10) is False)
check("spike guard: the house from the grid in a dear quarter before the sale counts too",
      plans.spike_sale_bought_back_dear(_sale, {"active": True, "blocks": [], "grid_units": [20]}, _buy, 0, 0.9, 0.10))
check("spike guard: a sale already running is never dropped",
      plans.spike_sale_bought_back_dear(_sale, _lowdear, _buy, 31, 0.9, 0.10) is False)
_nos = plans.without_spike_sale({**_sale, "charge_needed_kwh": 4.0})
check("spike guard: dropping the sale keeps the charge",
      _nos["discharge_target_kwh"] == 0 and _nos["discharge_start_unit"] == _nos["discharge_end_unit"]
      and _nos["charge_end_unit"] == 4 and _nos["charge_needed_kwh"] == 4.0)


# ---------------------------------------------------------------------------
# 2026.12.2: the spike charge window split - the battery filled in the
# cheapest run that brings it to full, the rest of the window (where buying
# pays) the house from the grid; the battery holds still there.
# ---------------------------------------------------------------------------
_wkw = dict(usage=[1.6] * 40, low_threshold_kwh=3.0, upper_limit_kwh=30.0, high_threshold_kwh=33.0,
            spike_margin=0.10, charge_speed_kw=7.0, spike_discharge_speed_kw=15.0, neg_plan={"active": False},
            minimum_charge_target_kwh=2.0, spike_floor_kwh=4.5, min_block_units=3)
# night 0.40 (units 0-31) with the cheapest stretch 0.38 at units 20-31, a dear day, peak 0.95 at unit 64
_wp = [0.40] * 20 + [0.38] * 12 + [0.85] * 32 + [0.95] * 4 + [0.40] * 28
_wf = [12.0 - 1.6 * h for h in range(30)]
_ws = plans.compute_spike_plan(None, cur_unit=0, all_price=_wp, battery_forecast=_wf, **_wkw)
check("spike split: the charge is the cheapest stretch that fills the battery, inside the window",
      _ws["active"] and _ws["window_start_unit"] <= _ws["charge_start_unit"] < _ws["charge_end_unit"] <= _ws["window_end_unit"]
      and _ws["charge_end_unit"] - _ws["charge_start_unit"] < _ws["window_end_unit"] - _ws["window_start_unit"])
check("spike split: the rest of the window is the house from the grid, never in the charge",
      _ws["grid_units"] and not any(_ws["charge_start_unit"] <= u < _ws["charge_end_unit"] for u in _ws["grid_units"]))
check("spike split: the house from the grid only where buying pays (<= (0.95 - 0.10) x losses), not at 0.85",
      all(_wp[u] <= (0.95 - 0.10) for u in _ws["grid_units"]))
_wl = plans.spike_levels(_wf, 0, _ws["charge_start_unit"], _ws["charge_end_unit"], _ws["effective_charge_per_unit"],
                         30.0, grid_units=_ws["grid_units"])
check("spike split: full by the end of its charge", _wl[min((_ws["charge_end_unit"] - 1) // 4, len(_wl) - 1)] >= 30.0 - 0.05)
_hl = plans.spike_levels([10.0, 9.0, 8.0, 7.0], 0, 12, 12, 0.0, 30.0, grid_units=range(0, 8))
check("spike levels: the house from the grid holds the battery (hours 1-2 stay at 10)",
      abs(_hl[1] - 10.0) < 1e-9 and abs(_hl[2] - 9.0) < 1e-9)
_mg = plans.with_spike_grid({"active": True, "grid_units": [5, 30], "grid_unit_kwh": [0.4, 0.4]},
                            {"active": True, "grid_units": [1, 2], "grid_unit_kwh": [0.3, 0.3],
                             "charge_start_unit": 3, "charge_end_unit": 8})
check("cards: the spike's house-from-the-grid quarters join the low plan's, none inside the spike charge",
      _mg["grid_units"] == [1, 2, 30])
check("balance hold: a charge has to end at least this full", plans.BALANCE_HOLD_SOC == 99.5)


# ---------------------------------------------------------------------------
# 2026.12.4: a spike plan without a sale says why, and its status says it
# only charges.
# ---------------------------------------------------------------------------
check("spike sale reason: planned when it sells", _sp_hi["sale_reason"] == "planned")
check("spike sale reason: too small (< 1 kWh)", _sp_small["sale_reason"] == "too_small")
_sp_floor = plans.compute_spike_plan(None, cur_unit=0, all_price=_pk, battery_forecast=[25.0] * 30,
                                     spike_floor_kwh=31.0, **_skw2)
check("spike sale reason: below the floor", _sp_floor["sale_reason"] == "below_floor" and _sp_floor["discharge_target_kwh"] == 0)
check("spike sale reason: bought back dearer", _nos["sale_reason"] == "bought_back_dear")
check("spike status: Charge only when nothing is sold",
      display.spike_status_text({"active": True, "day_min_price": 0.38, "day_max_price": 0.93, "discharge_target_kwh": 0.0})
      == "Charge only (€0.38 → €0.93)")
check("spike status: Active when it sells",
      display.spike_status_text({"active": True, "day_min_price": 0.38, "day_max_price": 0.93, "discharge_target_kwh": 3.9})
      .startswith("Active"))



# ---------------------------------------------------------------------------
# 2026.12.5: the spike charge block sized with what each quarter really adds.
# A window starting before 22:00 has a few fast evening quarters, the rest at
# the night limit - the window's average made the night block too short.
# ---------------------------------------------------------------------------
_nr_rates = [1.48] * 2 + [0.35] * 94                         # 21:30-22:00 fast, then the night limit
_nr_kw = dict(_wkw, usage=[0.8] * 40, charge_speed_kw=5.5, min_block_units=3)
_nr_p = [0.42] * 18 + [0.40] * 18 + [0.45] * 28 + [0.95] * 4 + [0.40] * 28
_nr_f = [24.0 - 0.2 * h for h in range(30)]
_nr = plans.compute_spike_plan(None, cur_unit=0, all_price=_nr_p, battery_forecast=_nr_f, charge_rates=_nr_rates,
                               **{k: v for k, v in _nr_kw.items() if k != "upper_limit_kwh"}, upper_limit_kwh=30.0)
_nr_lv = plans.spike_levels(_nr_f, 0, _nr["charge_start_unit"], _nr["charge_end_unit"], _nr["effective_charge_per_unit"],
                            30.0, grid_units=_nr["grid_units"], rates=_nr["grid_rates"])
check(f"spike split: the block is sized with each quarter's rate ({_nr['charge_start_unit']}-{_nr['charge_end_unit']}),"
      " full by its end at those rates - one quarter less would fall short",
      _nr["active"] and len(_nr["grid_rates"]) == _nr["charge_end_unit"] - _nr["charge_start_unit"]
      and plans.spike_levels(_nr_f, 0, _nr["charge_start_unit"] + 1, _nr["charge_end_unit"], 0.46, 30.0,
                             rates=_nr["grid_rates"][1:])[4] < 30.0 - 0.05
      and _nr_lv[min((_nr["charge_end_unit"] - 1) // 4, len(_nr_lv) - 1)] >= 30.0 - 0.05)
_rl = plans.spike_levels([10.0] * 4, 0, 0, 8, 1.0, 30.0, rates=[0.5] * 4 + [0.25] * 4)
check("spike levels: per-quarter rates instead of the average (2 kWh, then 1 kWh)",
      abs(_rl[0] - 12.0) < 1e-9 and abs(_rl[1] - 13.0) < 1e-9)
_rl0 = plans.spike_levels([10.0] * 4, 0, 0, 8, 0.5, 30.0)
check("spike levels: without rates every quarter adds the average", abs(_rl0[1] - 14.0) < 1e-9)
_ce_now = datetime(2026, 11, 9, 23, 0, tzinfo=ZoneInfo("Europe/Amsterdam"))
_ce_r = forecasting.grid_charge_rates([-0.2] * 48, _ce_now, 5.5, 5.5, 192, 0.9, 0.95, night_kw=1.2, night_battery=True)
check(f"night limit on the battery: a quarter adds the limit at the charge efficiency ({_ce_r[92]})",
      abs(_ce_r[92] - (1.2 * 0.9 + 0.2 / 0.95) / 4) < 1e-4)



# ---------------------------------------------------------------------------
# 2026.12.5: while tomorrow's prices aren't known, what's needed after the
# known prices only in quarters cheaper than the cheapest quarter of the last
# known hour (the estimate for the night after it) - the rest waits.
# ---------------------------------------------------------------------------
_lm_buy = [0.80, 0.80, 0.50, 0.50, 0.49, 0.48, 0.48, 0.48]
_lm_est = price_reference.night_estimate(_lm_buy, 16.0)
check("night estimate: the cheapest quarter of the last known hour", _lm_est == 0.48)
check("night estimate: none with 6 hours of known prices left or fewer",
      price_reference.night_estimate(_lm_buy, 6.0) is None and price_reference.night_estimate(_lm_buy, 6.5) == 0.48)


def _lm_plan(buy, later_max):
    return plans._schedule_charge([(12, 2.0, True)], [1.0] * 8, buy, buy, 0, 8, 1.0, 1.0, 1, [], 0, 30.0,
                                  later_max=later_max)


check("after the known prices: without the estimate in the cheapest known quarters",
      sorted(_lm_plan(_lm_buy, None)) == [5, 6])
check("after the known prices: nothing at the night's price before midnight - it waits",
      _lm_plan(_lm_buy, _lm_est) == [])
_lm_cheap = [0.30, 0.31, 0.50, 0.50, 0.49, 0.48, 0.48, 0.48]
check("after the known prices: a quarter clearly cheaper than the night is still bought",
      sorted(_lm_plan(_lm_cheap, price_reference.night_estimate(_lm_cheap, 16.0))) == [0, 1])


# ---------------------------------------------------------------------------
# 2026.12.6: the spike charge window without its dear edges. A window that
# needs more than the night limit's slow quarters give grew into the evening
# peak's flank and the morning's rise; from both ends a quarter whose buy
# price is above the peak price x losses is left out, the night stays.
# ---------------------------------------------------------------------------
_ep = [0.88] * 4 + [0.70] * 2 + [0.45] * 24 + [0.40] * 4 + [0.45] * 8 + [0.75] + [0.90] * 21 + [0.95] * 4 + [0.45] * 28
_er = [1.6] * 6 + [0.32] * 36 + [1.5] * 54          # fast evening, the night limit, fast morning
_ef = [10.0 - 0.4 * h for h in range(30)]
_ekw = dict(_wkw, usage=[0.4] * 40, charge_speed_kw=5.5, charge_efficiency=0.9, discharge_efficiency=0.95)
_ecap = 0.95 * 0.9 * 0.95
_e = plans.compute_spike_plan(None, cur_unit=0, all_price=_ep, battery_forecast=_ef, charge_rates=_er, **_ekw)
check(f"spike edges: the dear evening and morning quarters left out ({_e['charge_start_unit']}-{_e['charge_end_unit']}),"
      " the night in between stays",
      _e["active"] and _e["charge_start_unit"] == 4 and _e["charge_end_unit"] == 43
      and all(_ep[u] <= _ecap for u in (_e["charge_start_unit"], _e["charge_end_unit"] - 1)))
check(f"spike edges: charges what the rest of the window gets ({_e['charge_needed_kwh']} kWh),"
      f" the sale on the lower level at the peak ({_e['level_at_peak_kwh']})",
      abs(_e["charge_needed_kwh"] - round(sum(_er[4:43]), 2)) < 0.01 and _e["level_at_peak_kwh"] < 30.0 - 1
      and 0 < _e["discharge_target_kwh"] <= _e["level_at_peak_kwh"] - _wkw["spike_floor_kwh"] + 1e-6)
_ep_ok = [0.80 if p > 0.45 and p < 0.95 else p for p in _ep]
_e_ok = plans.compute_spike_plan(None, cur_unit=0, all_price=_ep_ok, battery_forecast=_ef, charge_rates=_er, **_ekw)
check(f"spike edges: edges below the peak's worth stay in the window ({_e_ok['charge_start_unit']}-{_e_ok['charge_end_unit']})",
      _e_ok["charge_start_unit"] == 0 and _e_ok["charge_end_unit"] > 43)
_ep_mid = list(_ep)
_ep_mid[20] = 0.90
_e_mid = plans.compute_spike_plan(None, cur_unit=0, all_price=_ep_mid, battery_forecast=_ef, charge_rates=_er, **_ekw)
check("spike edges: a dear quarter in the middle of the night doesn't split the window",
      _e_mid["charge_start_unit"] == 4 and _e_mid["charge_end_unit"] == 43)
# the spike charge's quarters are blocked for the low charge plan: it takes
# the cheapest of the others; their prices still count for its limits
_bl_buy = [0.30, 0.30, 0.40, 0.41, 0.42, 0.50, 0.60, 0.70]

# ---------------------------------------------------------------------------
# 2026.12.8: the full charge's deficit from the start of the window it
# picks (found at the real rates), filled to 100 %, and waiting for
# tomorrow's prices while nothing is cheaper than the night estimate.
# ---------------------------------------------------------------------------
_fc_prices = [0.45] * 40 + [0.42] * 16 + [0.30] * 24 + [0.25] * 16
_fc_fcst = [round(8.0 - 0.4 * h, 2) for h in range(24)] + [0.0] * 24


def _fc_plan(**kw):
    return plans.compute_full_charge_plan(None, 0, datetime(2026, 1, 15, 0, 0), 7, 12.0, 53.0, 120, 30.0, 8.0, 16.5,
                                          [0.4] * 121, 10.0, _fc_prices, _fc_fcst, None, 55.8,
                                          charge_rates=[0.5] * 96, min_charge_units=3, **kw)


_fc_a = _fc_plan()
check(f"full charge: the deficit from the level where its window starts ({_fc_a['anchor_kwh']} at unit {_fc_a['anchor_unit']},"
      f" window from {_fc_a['start_unit']})",
      _fc_a["anchor_unit"] == _fc_a["start_unit"] - _fc_a["start_unit"] % 4
      and _fc_a["anchor_kwh"] == _fc_fcst[_fc_a["start_unit"] // 4])
_fc_b = _fc_plan(full_target_kwh=15.0)
check(f"full charge: filled to 100 % (deficit {_fc_b['deficit_kwh']} = 15 - {_fc_b['anchor_kwh']}), not to the max SOC",
      abs(_fc_b["deficit_kwh"] - (15.0 - _fc_b["anchor_kwh"])) < 0.01)
_fc_w = _fc_plan(full_target_kwh=15.0, later_max=0.22)
check("full charge: tomorrow unknown and nothing cheaper than the night estimate - it waits for the prices",
      not _fc_w["active"] and _fc_w.get("waiting_for_prices") is True)
_fc_n = _fc_plan(full_target_kwh=15.0, later_max=0.50)
check("full charge: all of the session cheaper than the night estimate - planned as usual",
      _fc_n["active"] and _fc_n["start_unit"] == _fc_b["start_unit"])

# ---------------------------------------------------------------------------
# 2026.12.8: a spike sale is one block of at least the minimum duration, its
# average above the floor and every quarter still earning (above the floor
# without the margin); the automatic safety buffer as a margin on the use
# until buying back pays.
# ---------------------------------------------------------------------------
_sb_price = [0.10] * 20 + [0.30] * 8 + [0.55, 0.45, 0.62, 0.70, 0.45, 0.30] + [0.10] * 62
_sb = plans.compute_spike_plan(None, cur_unit=0, battery_forecast=[10.0] * 30, min_block_units=3,
                               **{**_skw, "all_price": _sb_price})
check(f"spike sale: a block past a cheaper quarter, average above the floor ({_sb['discharge_start_unit']}-"
      f"{_sb['discharge_end_unit']}, was only the 2 quarters around the peak)",
      (_sb["discharge_start_unit"], _sb["discharge_end_unit"]) == (27, 33)
      and sum(_sb_price[27:33]) / 6 >= _sb["discharge_price_floor"]
      and min(_sb_price[27:33]) > 0.10)
_sb_short = plans.compute_spike_plan(None, cur_unit=0, battery_forecast=[10.0] * 30, min_block_units=3,
                                     **{**_skw, "all_price": [0.10] * 30 + [0.70] + [0.10] * 65})
check("spike sale: no block of the minimum duration above the floor - no sale",
      _sb_short["discharge_target_kwh"] == 0 and _sb_short["sale_reason"] != "planned")
_sb_fc = [10.0] * 8 + [8.0, 6.0] + [6.0] * 20
_sb_m0 = plans.compute_spike_plan(None, cur_unit=0, battery_forecast=_sb_fc, **_skw)
_sb_m3 = plans.compute_spike_plan(None, cur_unit=0, battery_forecast=_sb_fc, usage_margin_frac=0.3, **_skw)
check(f"spike sale: the automatic buffer as a margin on the use until buying back ({_sb_m0['discharge_desired_kwh']}"
      f" -> {_sb_m3['discharge_desired_kwh']})",
      abs((_sb_m0["discharge_desired_kwh"] - _sb_m3["discharge_desired_kwh"]) - 0.6) < 0.01)

# ---------------------------------------------------------------------------
# 2026.12.8: a scheduled full charge counts as a charge between a quarter
# from the grid and the full battery; its own quarters are never held.
# ---------------------------------------------------------------------------
_fs_rates = [0.5] * 12 + [0.0] * 4             # the full charge takes quarters 12-15
_fs_buy = [0.45] * 4 + [0.40] * 8 + [0.38] * 4
_fs_base = [10.0, 9.6, 9.2, 15.0]              # ... and fills the battery in hour 3
_fs_res = {}
for _fs_key, _fs_spare in (("without", None), ("with", {12: 1.45, 13: 1.45, 14: 1.45, 15: 1.45})):
    _fs_holds = []
    plans._schedule_charge([(16, 0.3, True)], _fs_rates, _fs_buy, _fs_buy, 0, 16, 0.5, 1.0, 1, _fs_base, 0, 15.0,
                           hold_rates=[0.1] * 16, hold_factor=1.0, holds_out=_fs_holds, deficit=True,
                           blocked_units={12, 13, 14, 15}, spare_units=_fs_spare)
    _fs_res[_fs_key] = _fs_holds
check(f"full charge ahead: the cheap quarters before it go from the grid ({_fs_res['without']} -> {_fs_res['with']})",
      not _fs_res["without"] and set(range(5, 12)) <= set(_fs_res["with"]))
check("full charge ahead: never the house from the grid in its own quarters",
      not set(_fs_res["with"]) & {12, 13, 14, 15})
_sun_now = datetime(2026, 1, 15, 21, 0, 0)
_sun_low = {"grid_units": [84, 85, 86, 87, 128, 129], "grid_unit_kwh": [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]}
_sun_w = display.grid_use_windows(_sun_low, 84, _sun_now, solar=[0.0] * 11 + [0.3, 0.4] + [0.0] * 20)
check(f"grid windows: sun only where it's forecast ({[w.get('sun') for w in _sun_w]})",
      [w.get("sun") for w in _sun_w] == [False, True])

# ---------------------------------------------------------------------------
# 2026.12.7: a running spike sale comes off the forecast only for what's left
# of it - the forecast starts from the battery as measured, with what's been
# sold already out of it.
# ---------------------------------------------------------------------------
_rs_raw = [12.0, 11.0, 10.5, 9.5, 8.5]
_rs_plan = {"active": True, "charge_start_unit": 30, "charge_end_unit": 30, "charge_needed_kwh": 0.0,
            "effective_charge_per_unit": 2.0, "charge_target_level_kwh": 20.0,
            "discharge_start_unit": 32, "discharge_end_unit": 40, "discharge_target_kwh": 10.0,
            "effective_discharge_per_unit": 1.25, "grid_units": []}
_rs = plans.compose_forecast_with_spike(_rs_raw, _rs_plan, 39, datetime(2026, 1, 15, 9, 48, 0), 20.0)
check(f"running spike sale: only the 12 minutes left of its last quarter come off ({_rs[0]} of {_rs_raw[0]}),"
      " not the whole sale again",
      abs(_rs[0] - (12.0 - 1.25 * 0.8)) < 0.02 and all(abs(a - b - (_rs[0] - 12.0)) < 0.02 for a, b in zip(_rs, _rs_raw)))
_rs_mid = plans.compose_forecast_with_spike(_rs_raw, _rs_plan, 34, datetime(2026, 1, 15, 8, 30, 0), 20.0)
check(f"running spike sale: halfway, the quarters left of it come off ({round(_rs_raw[0] - _rs_mid[0], 2)} kWh)",
      abs((_rs_raw[0] - _rs_mid[0]) - 6 * 1.25) < 0.02)
_rs_ahead = plans.compose_forecast_with_spike([20.0, 19.0, 18.0, 17.0], dict(_rs_plan, discharge_start_unit=34,
                                              discharge_end_unit=40, discharge_target_kwh=5.0), 28,
                                              datetime(2026, 1, 15, 7, 0, 0), 20.0)
check(f"planned spike sale: still the whole sale from the hour it starts in ({_rs_ahead})",
      _rs_ahead[0] == 20.0 and abs(_rs_ahead[1] - 14.0) < 0.01 and abs(_rs_ahead[3] - 12.0) < 0.01)

check("low charge plan: the spike charge's quarters are never chosen, the cheapest others are",
      sorted(plans._schedule_charge([(8, 2.0, True)], [1.0] * 8, _bl_buy, _bl_buy, 0, 8, 1.0, 1.0, 1, [], 0, 30.0,
                                    blocked_units={0, 1})) == [2, 3])
_bl_free, _bl_hold = [], []
plans._schedule_charge([(8, 0.5, False)], [1.0] * 8, _bl_buy, _bl_buy, 0, 8, 1.0, 1.0, 1, [], 0, 30.0,
                       hold_rates=[0.2] * 8, hold_factor=1.0, holds_out=_bl_free)
plans._schedule_charge([(8, 0.5, False)], [1.0] * 8, _bl_buy, _bl_buy, 0, 8, 1.0, 1.0, 1, [], 0, 30.0,
                       hold_rates=[0.2] * 8, hold_factor=1.0, holds_out=_bl_hold, blocked_units={0, 1})
check(f"low charge plan: no house from the grid in the spike charge's quarters ({_bl_free} -> {_bl_hold})",
      set(_bl_free) & {0, 1} and not set(_bl_hold) & {0, 1})


# --- 2026.12.10: a change of the wanted temperature (floor control) and the temporary temperature
_tr, _st, _why = floor_control.transition_step(None, None, 0.0, 21.0, 20.9)
check("change of target: the first target is the settled one", _tr is None and _st == 21.0 and _why is None)
_tr, _st, _why = floor_control.transition_step(None, 21.0, 0.0, 21.2, 20.9)
check("change of target: under 0.3 degC is no change", _tr is None and _st == 21.2)
_tr, _st, _why = floor_control.transition_step(None, 21.0, 100.0, 17.0, 20.9)
check("change of target: 4 degC lower starts a change", _tr and _tr["to"] == 17.0 and _tr["from_c"] == 21.0 and _st == 21.0)
_dl = floor_control.transition_deadline(_tr, 3600, [20.5, 19.5, 18.0, 17.1, 17.0])
check("change of target: deadline = the plan there + half its time", _dl == 3600 + 4 * 3600 + max(3 * 3600, 0.5 * (3600 + 4 * 3600 - 100.0)))
check("change of target: no deadline while the plan doesn't get there", floor_control.transition_deadline(_tr, 3600, [20.5, 19.5]) is None)
_tr2, _st2, _why2 = floor_control.transition_step(dict(_tr, deadline=None), _st, 200.0, 17.0, 17.15)
check("change of target: ends once the room is within 0.2", _tr2 is None and _st2 == 17.0 and _why2 == "reached")
_tr2, _st2, _why2 = floor_control.transition_step(dict(_tr, deadline=500.0), _st, 600.0, 17.0, 19.0)
check("change of target: ends at the deadline", _tr2 is None and _why2 == "deadline")
_tr2, _st2, _ = floor_control.transition_step(dict(_tr), _st, 300.0, 21.0, 19.0)
check("change of target: changed again before the room got there - a new change", _tr2["to"] == 21.0 and _tr2["since"] == 300.0)

heat_override = _load("heat_override")
_ov = {"t": 17.0, "until": 3600 * 10.0, "warm_from": None}
check("override: the temperature before the end time, the schedule after", heat_override.apply([21.0] * 12, 0, _ov) == [17.0] * 10 + [21.0] * 2)
check("override: without an end time all hours", heat_override.apply([21.0] * 3, 0, {"t": 17.0}) == [17.0] * 3)
check("override: due at the end time / the warm-up start", heat_override.due(_ov, 3600 * 10) == "until"
      and heat_override.due(dict(_ov, warm_from=7200.0), 7200) == "warm_up" and heat_override.due(_ov, 0) is None)

# ---------------------------------------------------------------------------
# The emergency reserve (as of 2026.12.14) - reserve.py
# ---------------------------------------------------------------------------
reserve = _load("reserve")
_rs_day = [1.2] * 6 + [0.5, 0.4, 0.3, 0.8] + [1.0] * 14
check("base load: a day's lowest three hours in a row", abs(reserve.day_low(_rs_day) - 0.4) < 1e-9)
check("base load: too few measured hours - no value", reserve.day_low([0.4] * 19 + [None] * 5) is None)
check("base load: a gap in the statistics (0 kWh) isn't a house", reserve.day_low([0.0] * 5 + [0.5] * 19) is None)


def _rs_base(levels):
    series, days = {}, []
    for d, lvl in enumerate(levels):
        hours = [(d * 24 + h) * 3600 for h in range(24)]
        days.append((str(d), hours))
        for h, e in enumerate(hours):
            series[e] = None if lvl is None else lvl + (0.7 if h >= 8 else 0.0)
    return reserve.base_load(series, days)


check("base load: under three measured days nothing", _rs_base([None] * 10 + [0.5] * 2) is None)
check("base load: three days are enough", _rs_base([None] * 10 + [0.5] * 3) == {"now_kw": 0.5, "normal_kw": 0.5, "days": 3})
check("base load: one odd day hardly counts", _rs_base([0.5] * 20 + [0.05] + [0.5] * 20)["normal_kw"] == 0.5)
_rs_b = _rs_base([0.5] * 40 + [1.7] * 14)
check("base load: a heater running for two weeks - higher now, the normal level stays", _rs_b["now_kw"] == 1.7 and _rs_b["normal_kw"] == 0.5)

_rs_full, _rs_now, _rs_f = reserve.floors([-1.0] * 48, 0, 0.5, 12, 30.0)
check("reserve: 12 h x 0.5 kW = 6 kWh while the house uses more than that", (_rs_full, _rs_now, _rs_f[0], _rs_f[30]) == (6.0, 6.0, 6.0, 6.0))
check("reserve: 0 hours = off", reserve.floors([-1.0] * 48, 0, 0.5, 0, 30.0) == (0.0, 0.0, [0.0] * 48))
check("reserve: no base load yet = off", reserve.floors([-1.0] * 48, 0, None, 12, 30.0)[2] == [0.0] * 48)
check("reserve: at most 80 % of a small battery", reserve.floors([-1.0] * 48, 0, 0.5, 24, 5.0)[0] == 4.0)
_rs_full, _rs_now, _rs_f = reserve.floors([-0.5] * 3 + [2.0] * 6 + [-0.5] * 39, 30, 0.5, 12, 30.0)
check("reserve: the sun takes over in 2.5 hours - only what's used until then", _rs_now == 1.25 and _rs_f[0] == 1.0 and _rs_f[2] == 0.0)
check("reserve: the night after the sun counts again", _rs_f[8] == 6.0)
_rs_net = [-0.5] * 6 + [0.4] * 3 + [-1.0] * 39
check("reserve: a little sun in between doesn't fill it up", reserve.floors(_rs_net, 0, 0.5, 12, 30.0)[1] == 4.8)

_rs_t = datetime(2026, 12, 1, 17, 20, tzinfo=_rp_tz.utc)
check("reserve: at or above it nothing to refill", reserve.catch_up(6.0, 6.0, None, _rs_t) is None)
_rs_c = reserve.catch_up(2.4, 6.0, None, _rs_t)
check("reserve: below it - 12 hours to refill, from the level it's at", _rs_c == {"until": (_rs_t + timedelta(hours=12)).timestamp(), "level": 2.4})
check("reserve: the 12 hours don't move along", reserve.catch_up(3.5, 6.0, _rs_c, _rs_t + timedelta(hours=5)) == _rs_c)
check("reserve: done once it's back", reserve.catch_up(6.0, 6.0, _rs_c, _rs_t + timedelta(hours=8)) is None)
_rs_e = reserve.eased([6.0] * 24, 3.5, _rs_c, _rs_t, True)
check("reserve: while refilling the level it started at, not the one now", _rs_e[:11] == [2.4] * 11 and _rs_e[13:] == [6.0] * 11)
check("reserve: can't hold with the house from the grid off", reserve.eased([6.0] * 24, 3.5, _rs_c, _rs_t, False)[0] == 0.0)
check("reserve: after the 12 hours in full", reserve.eased([6.0] * 24, 3.5, _rs_c, _rs_t + timedelta(hours=12), True) == [6.0] * 24)

# the charge plan: dips to 3 kWh, above the hard floor of 1.5 - with a reserve of 6 a must
_rs_fc = [12.0 - 0.5 * h for h in range(18)] + [3.0] * 30
_rs_kw = dict(now=datetime(2026, 12, 1, 0, 0), charge_speed_kw=7.0, low_threshold_kwh=3.0, minimum_charge_target_kwh=1.0,
              upper_limit_kwh=30.0, usage=[0.5] * 121, all_price=[0.30] * 20 + [0.10] * 8 + [0.30] * 164,
              planning_horizon_hours=47, battery_now_kwh=12.0, high_threshold_kwh=30.0, floor_kwh=1.5)
_rs_p0 = plans.compute_low_charge_plan(None, 0, _rs_fc, **_rs_kw)
# (the coordinator raises the threshold along with a reserve above it)
_rs_p1 = plans.compute_low_charge_plan(None, 0, _rs_fc, floor_by_hour=[6.0] * 48, **dict(_rs_kw, low_threshold_kwh=6.0))
check("reserve: without it nothing to charge", not _rs_p0.get("active"))
check("reserve: charged up to it, before the forecast gets below it, in the cheap quarters",
      _rs_p1.get("active") and _rs_p1["hard_deficit_kwh"] == 3.0 and _rs_p1["start_unit"] >= 20 and _rs_p1["end_unit"] <= 28)
check("reserve: a floor of 0 per hour changes nothing", plans.compute_low_charge_plan(None, 0, _rs_fc, floor_by_hour=[0.0] * 48, **_rs_kw) == _rs_p0)

# a sale leaves the reserve in the battery
_rs_sf = [20.0 - h for h in range(13)] + [8.0] * 7 + [16.0, 24.0, 32.0, 36.0] + [34.0] * 24
_rs_hd = dict(now=datetime(2026, 12, 1, 0, 0), discharge_speed_kw=7.0, high_threshold_kwh=30.0, low_threshold_kwh=1.5,
              usage=[0.5] * 121, all_price=[0.4] * 12 + [0.2] * 180, planning_horizon_hours=40, battery_now_kwh=20.0,
              safety_buffer_kwh=1.5)
_rs_s0 = plans.compute_high_discharge_plan(None, 0, _rs_sf, **_rs_hd)
_rs_s1 = plans.compute_high_discharge_plan(None, 0, _rs_sf, floor_by_hour=[6.0] * 48, **_rs_hd)
check("reserve: a sale stops at the reserve instead of minimum + buffer",
      _rs_s0["block_kwh"] == 5.0 and _rs_s1["block_kwh"] == 2.0)
check("reserve: lower than minimum + buffer it changes nothing for a sale",
      plans.compute_high_discharge_plan(None, 0, _rs_sf, floor_by_hour=[2.5] * 48, **_rs_hd) == _rs_s0)

# (2026.12.22) the spike and the negative price sale leave the reserve per hour too, not the day's highest
_rh_now = datetime(2027, 4, 20, 5, 0)
_rh_fc = [6.0, 5.5, 5.0, 6.0, 8.0, 11.0, 14.0] + [15.0] * 8 + [14.0, 13.0, 12.0, 11.0, 10.0, 9.0, 8.5] + [8.0] * 8
_rh_fl = [1.0, 0.5, 0.0] + [0.0] * 8 + [3.0] * 12 + [1.0] * 7       # little left to keep before the sun, all of it at night
_rh_nkw = dict(cur_unit=20, now=_rh_now, all_price=[0.2] * 44 + [-0.1] * 16 + [0.2] * 36, threshold=0.0, battery_forecast=_rh_fc,
               discharge_speed_kw=4.0, negative_price_charge_speed_kw=4.0, high_threshold_kwh=15.0)
_rh_n = [plans.compute_negative_price_plan(None, low_threshold_kwh=_l, floor_by_hour=_f, **_rh_nkw)["discharge_needed_kwh"]
         for _l, _f in ((3.0, None), (1.0, _rh_fl), (1.0, None), (1.0, [3.0] * 30))]
check("reserve per hour: before negative prices on a sunny day the sale goes on to the minimum", _rh_n == [2.0, 4.0, 4.0, 2.0])
check("reserve per hour: an hour before the charge that still needs it holds the sale back",
      plans.compute_negative_price_plan(None, low_threshold_kwh=1.0, floor_by_hour=[1.0, 3.5] + [0.0] * 20, **_rh_nkw)["discharge_needed_kwh"] == 2.0)
_rh_skw = dict(cur_unit=20, all_price=[0.05] * 24 + [0.10] * 4 + [0.50] * 4 + [0.10] * 64, battery_forecast=_rh_fc, usage=[0.5] * 30,
               low_threshold_kwh=1.0, upper_limit_kwh=15.0, high_threshold_kwh=15.0, spike_margin=0.05, charge_speed_kw=0.4,
               spike_discharge_speed_kw=12.0, neg_plan=None, minimum_charge_target_kwh=20.0, spike_floor_kwh=1.0)
_rh_s = [plans.compute_spike_plan(None, floor_by_hour=_f, **_rh_skw) for _f in (None, [0.0] * 30, _rh_fl, [3.0] * 30)]
check("reserve per hour: a spike in the morning before the sun is sold down to the minimum",
      _rh_s[0]["discharge_target_kwh"] == 4.0 and _rh_s[2]["discharge_target_kwh"] == 4.0 and _rh_s[2]["floor_kwh"] == 1.0)
check("reserve per hour: an hour that needs all of it holds the spike sale back",
      _rh_s[3]["discharge_target_kwh"] == 2.0 and _rh_s[3]["floor_kwh"] == 3.0)
check("reserve per hour: with the reserve off the spike plan is the same", _rh_s[0] == _rh_s[1])

# (2026.12.21) when the prices and the forecast are fetched
_ps_tz = ZoneInfo("Europe/Amsterdam")
_ps_day = datetime(2026, 11, 2, tzinfo=_ps_tz)


def _ps_run(made_at, prices_at=13 * 60 + 10, days=14, offset=400, start=_ps_day, down=()):
    """Fetches of a while, a cycle every minute: [(minute of the period, what for)], and per
    forecast the minutes until it was in. `made_at(day)`: minutes of the day one is made."""
    runs, fetched, have, made, failed, log, late = [], 0.0, -1, None, False, [], {}
    for n in range(days * 1440):
        now = datetime.fromtimestamp(start.timestamp() + n * 60, _ps_tz)
        day, minute = (now.date() - start.date()).days, now.hour * 60 + now.minute
        p = price_schedule.plan(now, fetched, made, price_schedule.learned(runs, now) if n % 5 == 0 or not log else _ps_run.times,
                                has_prices=have >= day, has_tomorrow=have > day, failed=failed, offset=offset)
        if n % 5 == 0 or not log:
            _ps_run.times = price_schedule.learned(runs, now)
        if now.timestamp() < p["next"]:
            continue
        fetched = now.timestamp()
        log.append((n, p["waiting"]))
        failed = n in down
        if failed:
            continue
        have = day + (minute >= prices_at)
        past = [start.timestamp() + (d * 1440 + m) * 60 for d in range(day + 1) for m in made_at(d) if d * 1440 + m <= n]
        if past and past[-1] != made:
            made = past[-1]
            runs.append(made)
            late[int(made - start.timestamp()) // 60] = n - int(made - start.timestamp()) // 60
    return log, late


_ps_log, _ps_late = _ps_run(lambda d: (240, 785))
_ps_week = [n for n, _ in _ps_log if n >= 7 * 1440]
print(f"  (fetches per day: first {sum(n < 1440 for n, _ in _ps_log)}, learned {len(_ps_week) / 7:.1f})")
check("fetching: with learned times fewer than half of every hour, a new forecast in within the quarter",
      len(_ps_week) / 7 <= 12 and max(v for k, v in _ps_late.items() if k >= 7 * 1440) <= 15 + 400 / 60)
check("fetching: tomorrow's prices within a quarter of being published, then no more for them",
      all(any(d * 1440 + 790 <= n <= d * 1440 + 805 for n, w in _ps_log if w == "prices") for d in range(14))
      and not any(w == "prices" and n % 1440 > 806 for n, w in _ps_log))
_ps_log, _ = _ps_run(lambda d: (240,) if d < 7 else ())
check("fetching: a forecast that stays away is waited for 2 hours, and its time is forgotten after a week",
      sum(w == "forecast" for n, w in _ps_log if 7 * 1440 <= n < 8 * 1440) == 8
      and not any(w == "forecast" for n, w in _ps_log if n >= 13 * 1440))
_ps_log, _ps_late = _ps_run(lambda d: (240,) if d < 6 else (540,), days=16)
check("fetching: a forecast moved to another time is found, and learned within days",
      max(_ps_late.values()) <= 181 and max(v for k, v in _ps_late.items() if k >= 9 * 1440) <= 22)
_ps_log, _ = _ps_run(lambda d: (240,), days=6, down=range(3 * 1440, 5 * 1440))
check("fetching: no prices at all today: every 15 minutes",
      [w for n, w in _ps_log if 4 * 1440 <= n < 5 * 1440].count("prices_now") >= 95)
_ps_log, _ = _ps_run(lambda d: (240,), days=8, down=range(7 * 1440 + 420, 7 * 1440 + 760))
_ps_gap = [n for n, _ in _ps_log if 7 * 1440 + 420 <= n <= 7 * 1440 + 760]
check("fetching: after a failure every hour", len(_ps_gap) >= 4 and all(b - a == 60 for a, b in zip(_ps_gap, _ps_gap[1:])))
_ps_now = _ps_day + timedelta(days=7, hours=12)
_ps_of = lambda *at: [(_ps_day + timedelta(days=d, minutes=m)).timestamp() for d, m in at]  # noqa: E731
check("fetching: a time counts when seen on 2 days, also around midnight; once, or on one day, doesn't",
      price_schedule.learned(_ps_of((5, 240), (6, 250), (6, 785), (7, 0), (4, 1435)), _ps_now) == [245, 1437])
check("fetching: one time a day is not learned from one day, nor from longer than a week ago",
      price_schedule.learned(_ps_of((6, 240), (6, 250)), _ps_now) == []
      and price_schedule.learned(_ps_of((0, 60), (0, 61)), _ps_now + timedelta(days=9)) == [])
check("fetching: at most 3 times a day are learned",
      len(price_schedule.learned(_ps_of(*[(d, h * 60) for d in (4, 5, 6) for h in range(24)]), _ps_now)) == 3)
check("fetching: a day when the clock changes has 92 or 100 quarters",
      [len(price_schedule.tomorrow(datetime(2026, m, d, 14, tzinfo=_ps_tz))) for m, d in ((3, 28), (10, 24), (11, 2))] == [92, 100, 96])
_ps_a = price_schedule.plan(_ps_day + timedelta(hours=13, minutes=3), 0.0 + (_ps_day + timedelta(hours=12)).timestamp(), None, [240],
                            has_prices=True, has_tomorrow=False, failed=False, offset=600)
check("fetching: every installation has its own start",
      _ps_a["waiting"] is None and _ps_a["next"] == (_ps_day + timedelta(hours=13, minutes=10)).timestamp())
check("fetching: the clock set back doesn't stop it",
      price_schedule.plan(_ps_day, (_ps_day + timedelta(days=3)).timestamp(), None, [], has_prices=True, has_tomorrow=False, failed=False)["next"]
      <= _ps_day.timestamp())

# (2026.12.16) the price forecast after the known prices
_pf_utc = ZoneInfo("UTC")
_pf_t0 = datetime(2026, 11, 24, tzinfo=_pf_utc)
_pf_mid = int(_pf_t0.timestamp())
_pf_read = price_forecast.read({"columns": ["time_utc", "known_market_price", "forecast_p50"], "forecast_made_at_utc": "2026-11-24T00:00:00Z",
                                "rows": [["2026-11-24T00:00:00Z", 0.1, None], ["2026-11-24T00:15:00Z", None, 0.2],
                                         ["2026-11-24T00:30:00Z", None, None], ["x", 0.1, 0.1], None]}, _pf_utc)
check("price forecast: the table is read, rows without a time or price are skipped",
      _pf_read == {"made": _pf_mid, "points": {_pf_mid: (0.1, None, None, None), _pf_mid + 900: (None, 0.2, None, None)}})
check("price forecast: no table gives nothing",
      price_forecast.read({}, _pf_utc)["points"] == {} and price_forecast.read(None, _pf_utc)["points"] == {})
_pf_pairs = [(0.05 + 0.002 * i, 1.21 * (0.05 + 0.002 * i) + 0.02) for i in range(96)]
_pf_line, _pf_why = price_forecast.fit(_pf_pairs)
check("price forecast: VAT and a fee in the price sensor are found from the known prices",
      _pf_why == "ready" and abs(_pf_line["a"] - 1.21) < 1e-4 and abs(_pf_line["b"] - 0.02) < 1e-4)
check("price forecast: too few or too flat prices -> no line yet",
      price_forecast.fit(_pf_pairs[:20]) == (None, "learning") and price_forecast.fit([(0.1, 0.12)] * 96) == (None, "learning"))
_pf_flat = [(0.1, 0.1 * 1.21 + 0.02)] * 96
check("price forecast: on a flat day the line from before stays while it fits",
      price_forecast.fit(_pf_flat, _pf_line) == (_pf_line, "kept") and price_forecast.fit([(0.1, 0.3)] * 96, _pf_line)[0] is None)
check("price forecast: a source that doesn't follow the price sensor isn't used",
      price_forecast.fit([(0.05 + 0.002 * i, 0.1 + 0.05 * ((i * 7) % 11) / 11) for i in range(96)], _pf_line) == (None, "mismatch"))
_pf_hour = [(0.05 + 0.002 * (i // 4) * 4 + 0.02 * (i % 4 - 1.5), 1.21 * (0.05 + 0.002 * (i // 4) * 4)) for i in range(96)]
check("price forecast: a price sensor with the hour's price in every quarter still gives the line",
      price_forecast.fit(_pf_hour)[1] == "ready" and abs(price_forecast.fit(_pf_hour)[0]["a"] - 1.21) < 1e-3)
check("price forecast: a cheap moment = the 6 cheapest of the next 24 hours plus the margin, not with too few hours",
      abs(price_forecast.cheap([0.1] * 24 + [0.3] * 72 + [0.0] * 96) - 0.11) < 1e-9 and price_forecast.cheap([0.1] * 60) is None)
_pf_lim = price_forecast.limit([0.30] * 40 + [0.10] * 56, 0.25)
check("price forecast: the limit is what's expected before the energy is needed, never above the night estimate",
      _pf_lim(40, 8) == 0.25 and abs(_pf_lim(60, 8) - 0.11) < 1e-9 and _pf_lim(2, 8) == 0.25 and abs(_pf_lim(200, 8) - 0.11) < 1e-9)
_pf_f = price_forecast.PriceForecast()
_pf_known = [0.05 + 0.002 * (i % 96) for i in range(96)]
_pf_table = {"columns": ["time_utc", "known_market_price", "forecast_p10", "forecast_p50", "forecast_p90"],
             "forecast_made_at_utc": _pf_t0.isoformat(),
             "rows": [[(_pf_t0 + timedelta(minutes=15 * i)).isoformat()] + ([_pf_known[i], None, None, None] if i < 96 else [None, 0.02, 0.05, 0.08])
                      for i in range(288)]}
_pf_new = _pf_f.update(_pf_table, _pf_known, _pf_mid, _pf_mid + 36000, _pf_utc)
check("price forecast: joined to the last known hour, the shift fades out",
      _pf_new and _pf_f.status == "ready" and len(_pf_f.price) == 192 and abs(_pf_f.price[0] - sum(_pf_known[-4:]) / 4) < 1e-4
      and abs(_pf_f.price[-1] - 0.05) < 0.005 and abs(_pf_f.high[0] - _pf_f.low[0] - 0.06) < 1e-4)
check("price forecast: the same one again is nothing new to store", not _pf_f.update(_pf_table, _pf_known, _pf_mid, _pf_mid + 36300, _pf_utc))
_pf_f.update(_pf_table, _pf_known, _pf_mid, _pf_mid + 31 * 3600, _pf_utc)
check("price forecast: too old -> not used", _pf_f.status == "too_old" and _pf_f.price == [])

# ... a charge for after the known prices waits when it's expected to be cheaper then
check("after the known prices with a price forecast: cheaper then than the cheap known quarters -> it waits",
      _lm_plan(_lm_cheap, price_forecast.limit([0.20] * 96, 0.48)) == [])
check("after the known prices with a price forecast: a dear one changes nothing",
      sorted(_lm_plan(_lm_cheap, price_forecast.limit([0.90] * 96, 0.48))) == [0, 1]
      and _lm_plan(_lm_buy, price_forecast.limit([0.90] * 96, 0.48)) == [])
_pf_c0 = _rf_z(8.75, 0.35)
_pf_kw = dict(sun=False, sun_min_a=13, price_ref=0.35)
_pf_c1 = evc.plan_full_by_ref(_rf_now, _rf_dl, 8.75, _rf_net, _rf_now, _rf_pr, _rf_ps, 1, 13, 13, price_later=[0.20] * 40, **_pf_kw)
_pf_c2 = evc.plan_full_by_ref(_rf_now, _rf_dl, 8.75, _rf_net, _rf_now, _rf_pr, _rf_ps, 1, 13, 13, price_later=[0.40] * 40, **_pf_kw)
check("full by with a price forecast: cheaper after the known prices -> it waits for them",
      _pf_c0["wait_kwh"] == 0 and _pf_c1["wait_kwh"] == 8.75 and abs(_pf_c1["price_ref"] - 0.21) < 1e-9)
check("full by with a price forecast: dearer after them -> the known quarters", _pf_c2["wait_kwh"] == 0)
check("full by with a price forecast that ends too early: last week's reference",
      evc.plan_full_by_ref(_rf_now, _rf_dl, 8.75, _rf_net, _rf_now, _rf_pr, _rf_ps, 1, 13, 13, price_later=[0.20] * 8, **_pf_kw) == _pf_c0)

# (2026.12.18) the draft plan after the known prices, in whole hours
_cp_at = lambda u: datetime(2026, 11, 24) + timedelta(minutes=15 * u)
_cp_u = {**{u: "grid" for u in range(97, 104)}, **{u: "charge" for u in range(104, 109)}, 119: "charge", 120: "charge"}
check("draft plan: an hour counts from half of it planned, a charge before the house from the grid",
      concept.hours_of(_cp_u) == {24: "grid", 25: "grid", 26: "charge", 29: "charge"})
_cp_b = concept.blocks(_cp_u, {u: 0.5 for u in _cp_u}, [0.2] * 192, _cp_at)
check("draft plan: hours next to each other are one block, with its energy and price",
      [(b["kind"], b["start"][11:16], b["stop"][11:16]) for b in _cp_b]
      == [("grid", "00:00", "02:00"), ("charge", "02:00", "03:00"), ("charge", "05:00", "06:00")] and _cp_b[0]["price"] == 0.2)
_cp_l = concept.Log()
_cp_d = datetime(2026, 11, 24).date()
_cp_n = _cp_l.note(_cp_d, _cp_u, [_cp_d + timedelta(days=1)], {}, [], _cp_at)
check("draft log: a day in 24 characters, kept once",
      _cp_n and _cp_l.days["2026-11-25"]["d1"] == "ggc--c" + "-" * 18
      and not _cp_l.note(_cp_d, _cp_u, [_cp_d + timedelta(days=1)], {}, [], _cp_at))
_cp_l.note(_cp_d, None, [], _cp_u, [_cp_d, _cp_d + timedelta(days=1)], _cp_at)
check("draft log: the real plan next to it, today isn't touched", _cp_l.days == {"2026-11-25": {"d1": "ggc--c" + "-" * 18, "real": "ggc--c" + "-" * 18}})
_cp_l.note(_cp_d + timedelta(days=62), None, [], {}, [], _cp_at)
check("draft log: older than 60 days is dropped", _cp_l.days == {})

# (2026.12.19) the reserve for the price sensor: the store first, then the source's real prices
_rs_now = datetime(2026, 11, 24, 14, 0)
_rs_none = {"today": None, "tomorrow": None, "today_stale": False, "tomorrow_stale": False, "stamped": False}
_rs_c = price_cache.PriceCache()
_rs_c.days = {"2026-11-24": [0.3] * 96}
_rs_r = _rs_c.resolve(_rs_none, _rs_now, lambda day: [0.1] * 96)
check("reserve: a stored day goes before it, a missing day comes from it, and the fault stays",
      _rs_r["today"] == [0.3] * 96 and _rs_r["tomorrow"] == [0.1] * 96 and _rs_r["fault"]
      and (_rs_c.source, _rs_c.tomorrow_source) == ("cached", "reserve") and "2026-11-25" not in _rs_c.days)
_rs_r = price_cache.PriceCache().resolve({**_rs_none, "today": [0.2] * 24}, _rs_now, lambda day: [0.1] * 96)
check("reserve: not after a list with a price per hour", _rs_r["tomorrow"] == [])
_rs_f = price_forecast.PriceForecast()
_rs_f.table = {"columns": ["time_utc", "known_market_price", "forecast_p50"],
               "rows": [[datetime.fromtimestamp(900 * i, timezone.utc).isoformat(), 0.1 if i < 96 else None, 0.2] for i in range(192)]}
_rs_a = _rs_f.real_day(0, 96, timezone.utc)
_rs_f.line = {"a": 1.21, "b": 0.01}
check("reserve: only with the line to the price sensor, and never an expected price",
      _rs_a is None and _rs_f.real_day(0, 96, timezone.utc) == [0.131] * 96 and _rs_f.real_day(900 * 96, 96, timezone.utc) is None)

# --- 2026.12.24: the settings screen on the status card ---
import re as _st_re
_st_tabs = _tpl[_tpl.index("const SETTINGS_TABS = ["):]
_st_tabs = _st_tabs[:_st_tabs.index("];")]
_st_keys = _st_re.findall(r'"([a-z_]+_[a-z_]+)"', _st_tabs)
const = sys.modules["ess_manager_pure.const"]
_st_want = {d[0] for d in const.NUMBER_DEFINITIONS
            if const.plan_for_entity_key(d[0]) not in (const.HP_STEERING_PLAN, const.FLOOR_PLAN)} | {"automatic_safety_buffer", "capacity_test", "dynamic_charge", "dynamic_discharge"}
check("settings screen: every tunable is on it exactly once, the heat pump's aren't",
      len(_st_keys) == len(set(_st_keys)) and set(_st_keys) == _st_want)
_st_names = _st_keys + ["tab_" + t for t in ("battery", "power", "prices", "care")] + [
    "g_" + g for g in _st_re.findall(r'\["([a-z]+)", \["', _st_tabs)]
check("settings screen: every name is there in English and Dutch",
      all(_tpl.count(f"st_{k}: ") == 2 for k in _st_names))
check("settings screen: the button and the screen itself are for admins only",
      "if (this._setOpen && this._isAdmin()) {" in _tpl and "    if (this._isAdmin()) {\n      const label = this._t(\"settings\");" in _tpl
      and "return !!(this._hass && this._hass.user && this._hass.user.is_admin);" in _tpl)

if FAILURES:
    print(f"{len(FAILURES)} check(s) FAILED:")
    for f in FAILURES:
        print(f" - {f}")
    sys.exit(1)
else:
    print("All checks passed.")
