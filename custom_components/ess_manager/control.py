"""Direct control - the pure part (no Home Assistant imports, unit-tested in
tests/test_pipeline.py).

Every cycle the planning engines produce a Status plus a control *action*
(see plans.compute_system_status_and_action). This module turns that action
into the battery power it stands for, using the same speeds the plans were
sized with, and then into the exact value to send to the user's setpoint
entity (unit, sign convention, idle value). controller.py does the
actual sending.

Power convention inside the integration: kW, positive = charge the battery,
negative = discharge - the same convention the grid/inverter setpoint
readback has always used (see compute_system_status).
"""
from __future__ import annotations

import math
from typing import Optional

ACTION_IDLE = "idle"
ACTION_CHARGE = "charge"
ACTION_DISCHARGE = "discharge"
ACTION_NEGATIVE_PRICE_CHARGE = "negative_price_charge"
ACTION_SPIKE_DISCHARGE = "spike_discharge"
# the house from the grid at low prices (as of 2026.10.41): the grid
# setpoint keeps the battery at 0 W - worked out every minute from the
# battery's measured power (coordinator)
ACTION_GRID_USE = "grid_use"
# solar export (as of 2026.10.41): the grid setpoint keeps the battery at a
# set charge power and sends the rest of the solar to the grid - never
# buying for it (coordinator)
ACTION_SOLAR_EXPORT = "solar_export"

# the yearly capacity test (as of 2026.12.25): the grid setpoint keeps the
# battery discharging at a set power - worked out from the battery's measured
# power, like the house from the grid (coordinator)
ACTION_CAPACITY_TEST = "capacity_test"

ACTIONS = (
    ACTION_IDLE,
    ACTION_CHARGE,
    ACTION_DISCHARGE,
    ACTION_NEGATIVE_PRICE_CHARGE,
    ACTION_SPIKE_DISCHARGE,
    ACTION_GRID_USE,
    ACTION_SOLAR_EXPORT,
    ACTION_CAPACITY_TEST,
)

UNIT_W = "W"
UNIT_KW = "kW"

SIGN_CHARGE_POSITIVE = "charge_positive"
SIGN_DISCHARGE_POSITIVE = "discharge_positive"


def action_power_kw(
    action: str,
    charge_speed_kw: float,
    discharge_speed_kw: float,
    negative_price_charge_speed_kw: float,
    spike_discharge_speed_kw: float,
) -> float:
    """The signed grid setpoint (kW, + = from the grid into the house and
    battery) an action stands for.

    Each action uses the speed its plan was sized with. The speeds are grid
    setpoints, not battery powers (as of 2026.10.27): the inverter takes
    that much from (or sends that much to) the grid, the house is covered
    out of it, and the battery gets the rest - never more than its own max
    speed, which the inverter limits by itself and the plans count with.
    So a speed above the battery's max isn't cut down here: the house keeps
    coming from the grid while the battery charges at its max. (Up to
    2026.10.26 it was limited to the max battery speed.) Unknown actions
    are treated as idle.
    """
    if action == ACTION_CHARGE:
        return max(charge_speed_kw, 0.0)
    if action == ACTION_NEGATIVE_PRICE_CHARGE:
        return max(negative_price_charge_speed_kw, 0.0)
    if action == ACTION_DISCHARGE:
        return -max(discharge_speed_kw, 0.0)
    if action == ACTION_SPIKE_DISCHARGE:
        return -max(spike_discharge_speed_kw, 0.0)
    return 0.0


def power_to_output(power_kw: float, unit: str, sign: str) -> float:
    """Signed battery power (kW, + = charge) -> the value in the output's
    own unit and sign convention."""
    value = power_kw * 1000.0 if unit == UNIT_W else power_kw
    if sign == SIGN_DISCHARGE_POSITIVE:
        value = -value
    return round(value, 0 if unit == UNIT_W else 3) + 0.0  # + 0.0 turns -0.0 into 0.0


def output_to_power_w(value: float, unit: str, sign: str) -> float:
    """The reverse of power_to_output, in W - used to read a number entity
    back as the setpoint when no separate readback sensor is configured."""
    watts = value if unit == UNIT_W else value * 1000.0
    if sign == SIGN_DISCHARGE_POSITIVE:
        watts = -watts
    return watts + 0.0


def readback_to_watts(value: float, unit: Optional[str], sign: str = SIGN_CHARGE_POSITIVE) -> float:
    """A grid/inverter setpoint readback (sensor, number or input_number -
    as of v0.3.4) in W with positive = charging the battery (the internal
    convention). The unit comes from the entity's own unit_of_measurement:
    kW and MW are converted, W or no unit is taken as W. `sign` is the
    polarity chosen in setup for that entity: with discharge_positive the
    value is flipped."""
    factor = {"kw": 1000.0, "mw": 1_000_000.0}.get((unit or "").strip().lower(), 1.0)
    watts = value * factor
    if sign == SIGN_DISCHARGE_POSITIVE:
        watts = -watts
    return watts + 0.0


def command_value(
    action: str, power_kw: float, unit: str, sign: str, idle_value: float, offset_kw: float = 0.0
) -> float:
    """The exact value to send. Idle sends the configured idle value as-is
    (already in the output's own unit and sign, e.g. 0 or -30), never a
    converted one. `offset_kw` (as of 2026.10.27: the car in a grid window)
    is added in the output's unit and sign."""
    extra = power_to_output(offset_kw, unit, sign) if offset_kw else 0.0
    if action == ACTION_IDLE or power_kw == 0:
        return float(idle_value) + extra
    return power_to_output(power_kw, unit, sign) + extra


def clamp_to_range(value: float, minimum: Optional[float], maximum: Optional[float]) -> float:
    """Keep a value inside a number entity's own min/max, so the write
    can't be rejected (or, worse, silently ignored) by the target entity."""
    if minimum is not None and value < minimum:
        value = minimum
    if maximum is not None and value > maximum:
        value = maximum
    return value


def write_tolerance(value: float, step: Optional[float]) -> float:
    """How far an entity's state may be from the value we sent and still
    count as 'already set' - half a step (entities round to their step), and
    never less than a tiny float epsilon."""
    if step is not None and step > 0 and math.isfinite(step):
        return max(step / 2.0, 1e-6)
    return 1e-6


def needs_write(
    desired: float,
    last_sent: Optional[float],
    current_state: Optional[float],
    tolerance: float,
    seconds_since_last_send: Optional[float],
    resend_after_seconds: float = 60.0,
) -> bool:
    """Whether to send `desired` this cycle.

    - Always when it differs from what we last sent (or nothing was sent
      yet, e.g. right after a restart).
    - For a target we can read back (`current_state` not None): also when
      the entity no longer shows it - someone or something else changed it -
      but at most once per `resend_after_seconds`, so an entity that lags or
      rounds differently isn't rewritten every cycle.
    """
    if last_sent is None or abs(desired - last_sent) > tolerance:
        return True
    if current_state is None:
        return False
    if abs(current_state - desired) <= tolerance:
        return False
    return seconds_since_last_send is None or seconds_since_last_send >= resend_after_seconds


# -- the setpoint set by hand on the status card (as of 2026.11.53) -------------------
# While Automatic control is off, the status card sets the grid setpoint by
# hand: a slider over +/- MANUAL_RANGE_KW (the inverter's whole range - the
# configured charge/discharge speeds would leave too little for the house on
# top), quick picks at MANUAL_QUICK_SHARE of the inverter's max charge and
# discharge power, plus idle.
ACTION_MANUAL = "manual"
MANUAL_RANGE_KW = 20.0
MANUAL_QUICK_SHARE = 0.8
# a W setpoint moves in steps of at least this much on the slider
MANUAL_MIN_STEP_KW = 0.1


def manual_range(unit: str, sign: str, entity_min: Optional[float], entity_max: Optional[float],
                 entity_step: Optional[float], max_charge_kw: float, max_discharge_kw: float) -> dict:
    """The slider for the setpoint by hand, in kW with + = charge: its range
    (+/- MANUAL_RANGE_KW, inside the entity's own min/max), its step (the
    entity's step, at least MANUAL_MIN_STEP_KW) and the quick picks (-range,
    -80 % discharge, +80 % charge, +range; rounded towards 0 on the step)."""
    lo, hi = -MANUAL_RANGE_KW, MANUAL_RANGE_KW
    ends = [output_to_power_w(v, unit, sign) / 1000.0 for v in (entity_min, entity_max) if v is not None]
    if len(ends) == 2:
        lo, hi = max(lo, min(ends)), min(hi, max(ends))
    step = (float(entity_step) / 1000.0 if unit == UNIT_W else float(entity_step)) if entity_step else MANUAL_MIN_STEP_KW
    step = max(step, MANUAL_MIN_STEP_KW)

    def on_step(kw: float) -> float:
        n = math.floor(abs(kw) / step + 1e-9)
        return round(math.copysign(n * step, kw), 3) + 0.0

    quick = [on_step(lo), on_step(-MANUAL_QUICK_SHARE * float(max_discharge_kw)),
             on_step(MANUAL_QUICK_SHARE * float(max_charge_kw)), on_step(hi)]
    quick = sorted({max(lo, min(hi, q)) for q in quick if q != 0})
    return {"min_kw": round(lo, 3), "max_kw": round(hi, 3), "step_kw": round(step, 3), "quick_kw": quick}


def manual_value(power_kw: float, unit: str, sign: str, entity_step: Optional[float]) -> float:
    """A setpoint by hand (kW, + = charge) in the output's own unit and sign,
    within +/- MANUAL_RANGE_KW and on the entity's step."""
    power_kw = max(-MANUAL_RANGE_KW, min(MANUAL_RANGE_KW, float(power_kw)))
    value = power_to_output(power_kw, unit, sign)
    if entity_step:
        value = round(round(value / float(entity_step)) * float(entity_step), 3)
    return value + 0.0
