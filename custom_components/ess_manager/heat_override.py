"""A temporary heat pump temperature (as of 2026.12.10, actions heat_pump_override /
heat_pump_override_end): both the day and the night temperature become one
value until it is released by hand - or, with an end time, until ESS Manager
releases it itself early enough that the room is back at the normal temperature
at the end time.

The release with an end time: once an hour the floor-and-room model (house_rc)
heats the house from its present state at the power the heat pump really gives
(the median of its complete running hours without hot water) under the weather
forecast; the hours it takes to reach the normal temperature (within
LOW_ROOM_C) times WARMUP_MARGIN go before the end time. The margin covers what
a running heat pump doesn't give (hot water, starts, a capped return) and a
house that warms slower than its model: in the replay with a house warming
slower than the model 1.5 brought the room to 20.8 at the end time, with the
model right it was there about 12 hours early (about 2 kWh)."""
from __future__ import annotations

import math
from typing import Any, Mapping, Optional, Sequence

from . import house_rc

HOUR = 3600
WARMUP_MARGIN = 1.5
WARMUP_HOURS = 96            # the warm-up is looked at this far ahead at most
POWER_MIN_HOURS = 3          # complete running hours needed for the measured power
NEAR_C = 0.2                 # reached: within this of the normal temperature


def due(override: Optional[Mapping[str, Any]], now_ts: float) -> Optional[str]:
    """Why the override ends now: "until" (the end time passed), "warm_up" (the
    warm-up has to start) or None (it goes on)."""
    if not override or override.get("t") is None:
        return None
    if override.get("until") is not None and now_ts >= float(override["until"]):
        return "until"
    if override.get("warm_from") is not None and now_ts >= float(override["warm_from"]):
        return "warm_up"
    return None


def apply(schedule: Sequence[float], hour0: int, override: Optional[Mapping[str, Any]]) -> list[float]:
    """The schedule per hour from hour0 with the override's temperature in the
    hours that start before its end time (all of them without one) - the plans
    see the normal temperature from the end time on."""
    out = list(schedule)
    if not override or override.get("t") is None:
        return out
    until = override.get("until")
    t = float(override["t"])
    for i in range(len(out)):
        if until is None or hour0 + i * HOUR < float(until):
            out[i] = t
    return out


def measured_power(records: Sequence[Mapping[str, Any]], fallback: float) -> tuple[float, str]:
    """The heat pump's power (thermal kW) while it runs: the median of the
    complete running hours without hot water, else `fallback` (the learned
    maximum)."""
    full = sorted(float(r["th_kwh"]) for r in records
                  if (r.get("run_s") or 0) >= 3500 and not r.get("dhw_s") and (r.get("th_kwh") or 0) > 0)
    if len(full) < POWER_MIN_HOURS:
        return float(fallback), "learned"
    n = len(full)
    mid = full[n // 2] if n % 2 else (full[n // 2 - 1] + full[n // 2]) / 2
    return round(mid, 3), "measured"


def warmup_hours(params: Sequence[float], state: Mapping[str, float], to: Sequence[Optional[float]],
                 sun: Sequence[Optional[float]], power_kw: float, target: float) -> Optional[int]:
    """Whole hours the model needs from `state` to bring the room within
    NEAR_C of `target` heating at `power_kw` all the time (to/sun per hour from
    now; a missing outdoor temperature is the last known one). WARMUP_HOURS when
    it doesn't get there within that (start at once), None without weather."""
    tos: list[float] = []
    last = None
    for v in list(to)[:WARMUP_HOURS]:
        last = float(v) if v is not None else last
        if last is None:
            return None
        tos.append(last)
    if not tos:
        return None
    while len(tos) < WARMUP_HOURS:
        tos.append(tos[-1])
    if float(state["tr"]) >= target - NEAR_C:
        return 0
    tau = params[6]
    a = math.exp(-1.0 / max(tau, 0.05))
    sf, sun_f = float(state.get("sun_f", 0.0)), []
    for i in range(WARMUP_HOURS):
        v = sun[i] if i < len(sun) else 0.0
        sf = a * sf + (1 - a) * (v or 0.0)
        sun_f.append(sf)
    temps, _, _ = house_rc.run(params, float(state["tf"]), float(state["tr"]), [power_kw] * WARMUP_HOURS, tos, sun_f)
    return next((k + 1 for k, t in enumerate(temps) if t >= target - NEAR_C), WARMUP_HOURS)


def release_at(until_ts: float, hours: Optional[int], margin: float = WARMUP_MARGIN) -> Optional[float]:
    """When the override must be let go to have the room back at the end time."""
    if hours is None:
        return None
    return until_ts - margin * hours * HOUR
