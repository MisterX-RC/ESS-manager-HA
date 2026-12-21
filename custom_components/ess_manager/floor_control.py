"""Floor control (as of 2026.10.23) - ESS Manager heats the floor itself.

The thermostat switches the heat pump on until the room reaches its
setpoint; by then the floor (2-3 hours delay) still holds heat that comes
out afterwards, so the room overshoots. Here the hour-by-hour house model
plans the heat per hour that keeps the room on its wanted temperature
(starting to ease off before the room is there, because it knows the floor
keeps giving), and ESS Manager turns that heat into:

- a return temperature setpoint for the heat pump: the floor gives off heat
  in proportion to (mean water temperature - room), learned from the
  supply / return temperatures, the room and the heat pump's thermal power
  (U, kW per degC; the mean water temperature is the return + half the
  supply-return difference). Little heat needed -> a low setpoint -> a
  better COP;
- heat demand on/off: on when the heat owed (planned minus delivered) is
  worth a run, off once it's delivered - with a minimum run and off time
  for the compressor and hard comfort limits.

Three stages, chosen on the heat pump card and each only once the one
before has proven itself:

- watch: everything as before (the thermostat switches, the return
  setpoint untouched); ESS Manager learns U, the heat pump's power range
  and the supply-return difference, and shows what it would do;
- setpoint: ESS Manager sets the return setpoint, the thermostat still
  switches heat demand - once the floor's emission is learned well enough;
- full: ESS Manager also switches heat demand; the thermostat is only where
  the wanted temperature is set - once the heat pump followed the setpoints
  well for a day's worth of running hours and the house model passed its
  self-check.

The supply and return sensors sit in the heat pump: with the circulation
pump stopped they warm up from the cabinet, so only samples with the pump
running (and settled for SETTLE_S) count. With a floor sensor in the
screed (optional, as of 2026.11.61) the emission is learned twice - against
the room and against the floor - and the floor's is used once it fits and
the sensor has a value, else the room's; the minimum floor temperature is
then the measured floor temperature, watched every cycle.

Pure Python (no Home Assistant), unit-tested in tests/test_pipeline.py.
"""
from __future__ import annotations

import math

from typing import Any, Optional, Sequence

MODE_WATCH = "watch"
MODE_SETPOINT = "setpoint"
MODE_FULL = "full"
MODES = (MODE_WATCH, MODE_SETPOINT, MODE_FULL)
STAGE_OFF = "off"            # not configured
STAGE_COOLING = "cooling"    # the heat pump cools (summer): floor control steps aside
STAGES = (STAGE_OFF, *MODES, STAGE_COOLING)

PUMP_RUNNING_PCT = 5.0
SETTLE_S = 600               # the water needs this long to come back from the floor
# with the heat pump's status known (as of 2026.11.13, a Qube as a device):
# only minutes it heats the floor count, from HEAT_SETTLE_S after the
# compressor got there - the pump already ran, the water is the floor's
HEAT_SETTLE_S = 180
HP_HEATING = "heating"
HP_HOT_WATER = ("heating_dhw", "anti_legionella")
VALVE_HOT_WATER = "dhw"
# the return setpoint down while the compressor runs (as of 2026.11.33): one
# step at a time, the next once the return is this close to the setpoint
HP_RUNNING = (HP_HEATING, "compressor_startup")
RETURN_NEAR_C = 0.1
MIN_RUN_S = 45 * 60          # compressor: at least this long on ...
MIN_OFF_S = 20 * 60          # ... and off
SP_LIMITS = (20.0, 35.0)     # return setpoint, degC (within the entity's own range)
SP_WRITE_EVERY_S = 300
MIN_EMIT_HOURS = 30          # settled running hours to learn the floor from
REF_ROOM = "room"            # the emission's reference temperature (as of 2026.11.61) ...
REF_SLAB = "slab"            # ... or the floor sensor in the screed
EMIT_MAX_ERR = 0.25          # mean error of the emission model, share of the power
MIN_RESPONSE_HOURS = 24      # running hours in the setpoint stage at most ...
RESPONSE_MAX_ERR = 0.30      # ... with the heat pump following the target power this well
# (as of 2026.11.44) fewer when the heat pump follows steadily: the hours'
# errors (|delivered - target| / target) on average RESPONSE_Z standard errors
# below RESPONSE_MAX_ERR - but at least RESPONSE_MIN_HOURS, spread over at
# least RESPONSE_MIN_PERIODS separate heating periods (runs more than
# RESPONSE_PERIOD_GAP_H apart, e.g. different nights): the test is about the
# heat pump following the setpoint in different situations, not only about
# the spread of a few hours of the same night
RESPONSE_MIN_HOURS = 8
RESPONSE_MIN_PERIODS = 3
RESPONSE_PERIOD_GAP_H = 6
RESPONSE_Z = 2.0
COMFORT_BAND = 1.0           # degC from the wanted temperature: heat on / off regardless
COMFORT_HARD = 1.5           # degC: also outside the minimum run / off time
# (as of 2026.11.61, Timo) while the minimum floor temperature asks for heat the
# "too warm" side gives way further: off at 2 degC too warm (2.5: straight away)
MIN_FLOOR_COMFORT_BAND = 2.0
MIN_FLOOR_COMFORT_HARD = 2.5
DEBT_CAP_H = 2.0             # heat owed / ahead at most this many hours of maximum power
# (as of 2026.11.70) a run starts once the heat owed is worth this many minimum
# runs (the minimum run time stays a minimum, the run goes on until the owed
# heat is in). 1.5 in 2026.11.70 gave runs of 1-2 hours: the floor took a lot
# at once and cooled down far before the next one; 1.0 (2026.11.71, Timo) gives
# runs of about 45-60 minutes and a steadier floor, played on measured data
# with the same comfort (a few more starts, none by the heat pump itself)
START_DEBT_RUNS = 1.0
# (as of 2026.11.73) the room below the comfort band (this far under the wanted
# temperature): a run starts as soon as heat is owed, not after a whole run's worth
LOW_ROOM_C = 0.2
LOW_ROOM_DEBT_KWH = 0.05
HW_RECOVER_S = 4 * 3600   # (2026.11.77) after hot water: the day error waits at most this long for the room
RECORD_HOURS = 21 * 24
DEFAULT_P_MIN = 1.0          # kW, until learned
DEFAULT_COP = 3.5


def _pct(values: list[float], p: float) -> float:
    s = sorted(values)
    return s[min(len(s) - 1, max(0, int(round(p * (len(s) - 1)))))]


def fit_emission(records: list[dict[str, Any]], ref: str = REF_ROOM) -> dict[str, Any]:
    """U (kW per degC of mean water - reference temperature), the supply-
    return difference, the heat pump's power range, from the settled running
    hours. The reference is the room, or (`ref` REF_SLAB) the floor sensor -
    then only the hours that have it. Checked on the newest quarter of the
    hours (fitted on the rest); `ok` when enough hours and a small enough
    error."""
    # as of 2026.11.13: once hours come with the heat pump's status (heat_s),
    # only those - the hours before it counted its waits and hot water too
    if any("heat_s" in r for r in records):
        records = [r for r in records if "heat_s" in r]
    rows = [r for r in records if (r.get("run_s") or 0) >= 1800 and r.get("p_th") and r.get("t_sup") is not None
            and r.get("t_ret") is not None]
    slab = ref == REF_SLAB
    pts = []
    for r in rows:
        t_ref = r.get("t_slab") if slab else r.get("t_room")
        if t_ref is None:
            continue
        x = (r["t_sup"] + r["t_ret"]) / 2 - t_ref
        if x > 0.5 and r["p_th"] > 0.1:
            pts.append((x, r["p_th"], r["t_sup"] - r["t_ret"]))
    out: dict[str, Any] = {"n": len(pts), "slab": slab, "ref": ref, "ok": False, "u": None, "err": None,
                           "delta": None, "p_min": None, "p_max": None}
    if len(pts) < 8:
        return out

    def fit(ps):
        sxx = sum(x * x for x, _, _ in ps)
        return sum(x * y for x, y, _ in ps) / sxx if sxx > 1e-9 else None

    u = fit(pts)
    if not u or u <= 0:
        return out
    split = int(len(pts) * 0.75)
    train, test = pts[:split], pts[split:]
    u_train = fit(train) if len(train) >= 6 else u
    check = test if len(test) >= 4 and u_train else pts
    uu = u_train if check is test else u
    err = sum(abs(y - uu * x) for x, y, _ in check) / max(sum(y for _, y, _ in check), 1e-9)
    powers = [y for _, y, _ in pts]
    out.update({
        "u": round(u, 4), "err": round(err, 3),
        "delta": round(_pct([d for _, _, d in pts], 0.5), 2),
        "p_min": round(_pct(powers, 0.1), 2), "p_max": round(_pct(powers, 0.9), 2),
    })
    out["ok"] = len(pts) >= MIN_EMIT_HOURS and err <= EMIT_MAX_ERR
    return out


def fit_models(records: list[dict[str, Any]]) -> dict[str, Any]:
    """(as of 2026.11.61) The emission against the room (the model's own
    keys, as before) and, apart, against the floor sensor (`slab_fit`) on the
    hours that have it - the room's keeps floor control going when the
    floor's doesn't fit (yet) or the sensor drops out."""
    model = fit_emission(records, REF_ROOM)
    sf = fit_emission(records, REF_SLAB)
    model["slab_fit"] = {k: sf.get(k) for k in ("u", "err", "n", "ok")}
    return model


def active_model(model: Optional[dict[str, Any]], t_slab: Optional[float]) -> dict[str, Any]:
    """The emission floor control works with this cycle (as of 2026.11.61):
    the floor's when it fits and the floor sensor has a value, else the
    room's; `ref` says which, `ref_reason` why not the floor's. The supply-
    return difference and the power range are the heat pump's, the same for
    both."""
    model = dict(model or {})
    sf = model.pop("slab_fit", None) or {}
    if sf.get("ok") and sf.get("u") and t_slab is not None:
        return {**model, "u": sf["u"], "err": sf.get("err"), "n": sf.get("n"), "ok": True, "slab": True,
                "ref": REF_SLAB, "ref_reason": None}
    if not sf.get("n") and t_slab is None:
        reason = "no_sensor"
    elif t_slab is None:
        reason = "sensor_unavailable"
    elif (sf.get("n") or 0) < MIN_EMIT_HOURS:
        reason = "slab_learning"
    else:
        reason = "slab_inaccurate"
    return {**model, "slab": False, "ref": REF_ROOM, "ref_reason": reason}


def slab_room_conductance(model: Optional[dict[str, Any]]) -> Optional[float]:
    """kW per degC of floor (screed) above the room (as of 2026.11.61): the
    room's emission is water -> room, the floor's water -> screed, in series
    1/U_room = 1/U_slab + 1/k. Until the floor's is learned (or when the two
    don't make sense together) the room's U - less heat than the floor
    really gives, the measurement catches the rest."""
    model = model or {}
    ru = model.get("u") if model.get("ok") else None
    if not ru:
        return None
    sf = model.get("slab_fit") or {}
    su = sf.get("u") if sf.get("ok") else None
    if su and su > ru * 1.2:
        return round(min(1.0 / (1.0 / ru - 1.0 / su), ru * 5.0), 4)
    return ru


def response_check(records: list[dict[str, Any]], since_ts: Optional[float]) -> dict[str, Any]:
    """How well the heat pump delivered the target power while ESS Manager
    set the return setpoint (settled running hours since `since_ts`)."""
    rows = [r for r in records if since_ts is not None and r["h"] >= since_ts and (r.get("run_s") or 0) >= 1800
            and r.get("p_th") and r.get("p_target")]
    if not rows:
        return {"n": 0, "err": None, "ok": False, "needed": MIN_RESPONSE_HOURS, "periods": 0}
    err = sum(abs(r["p_th"] - r["p_target"]) for r in rows) / max(sum(r["p_target"] for r in rows), 1e-9)
    # (as of 2026.11.44) the hours needed follow how steadily it followed, and
    # they have to come from several separate heating periods
    rel = [abs(r["p_th"] - r["p_target"]) / r["p_target"] for r in rows]
    mean = sum(rel) / len(rel)
    sd = (sum((v - mean) ** 2 for v in rel) / (len(rel) - 1)) ** 0.5 if len(rel) > 1 else None
    if sd is None or mean >= RESPONSE_MAX_ERR:
        needed = MIN_RESPONSE_HOURS
    else:
        raw = math.ceil((RESPONSE_Z * sd / (RESPONSE_MAX_ERR - mean)) ** 2 - 1e-9)
        needed = min(max(raw, RESPONSE_MIN_HOURS), MIN_RESPONSE_HOURS)
    hours = sorted(r["h"] for r in rows)
    periods = 1 + sum(1 for a, b in zip(hours, hours[1:]) if b - a > RESPONSE_PERIOD_GAP_H * 3600)
    ok = len(rows) >= needed and periods >= RESPONSE_MIN_PERIODS and err <= RESPONSE_MAX_ERR
    return {"n": len(rows), "err": round(err, 3), "ok": ok, "needed": needed, "periods": periods,
            "min_periods": RESPONSE_MIN_PERIODS, "sd": round(sd, 3) if sd is not None else None}


def return_setpoint(model: dict[str, Any], p_kw: float, t_ref: float, lo: float, hi: float, step: float) -> Optional[float]:
    """The return setpoint that makes the floor give off `p_kw`."""
    u, delta = model.get("u"), model.get("delta")
    if not u or delta is None:
        return None
    sp = t_ref + max(p_kw, 0.0) / u - delta / 2
    sp = min(max(sp, lo), hi)
    if step and step > 0:
        sp = round(round(sp / step) * step, 2)
    return min(max(sp, lo), hi)


# (as of 2026.11.45) the minimum floor temperature set on the card: the mean
# water temperature ((supply + return) / 2) the floor is kept at at least -
# with the pump stopped the water can't be measured, so it's planned as the
# heat the floor gives off at that temperature (U x (minimum - reference)),
# per hour, and the return setpoint never asks for less. 0 = off.
# (as of 2026.11.61) With a floor sensor it's the measured floor temperature:
# watched every cycle (too cold below the minimum - MIN_FLOOR_HYST until the
# minimum + MIN_FLOOR_HYST), planned as the heat a floor at the minimum gives
# the room (slab_room_conductance).
MIN_FLOOR_OFF = 0.0
MIN_FLOOR_HOURS = 24          # the "too warm" limit: averaged over the next day
MIN_FLOOR_HYST = 0.2          # degC around the minimum for the measured floor


def floor_cold(prev: bool, t_slab: Optional[float], t_min: Optional[float]) -> bool:
    """The measured floor below the minimum (as of 2026.11.61): too cold under
    the minimum - MIN_FLOOR_HYST, warm enough again from the minimum +
    MIN_FLOOR_HYST; False without a reading or a minimum."""
    if t_slab is None or not t_min or t_min <= MIN_FLOOR_OFF:
        return False
    return t_slab < t_min + MIN_FLOOR_HYST if prev else t_slab < t_min - MIN_FLOOR_HYST


def min_floor_heat(model: dict[str, Any], t_min: Optional[float], refs: list[Optional[float]]) -> list[float]:
    """The heat per hour (thermal kW) the floor gives off with its water at
    `t_min` (mean) - one per reference temperature (the wanted room per hour,
    or the floor sensor when the model learned on it); empty when off."""
    u = model.get("u")
    if not u or not t_min or t_min <= MIN_FLOOR_OFF:
        return []
    return [round(max(u * (t_min - r), 0.0), 3) if r is not None else 0.0 for r in refs]


def min_floor_setpoint(model: dict[str, Any], t_min: Optional[float], step: float) -> Optional[float]:
    """The lowest return setpoint that keeps the mean water at `t_min` while
    the heat pump runs (return = mean - half the supply-return difference),
    rounded up to the entity's step; None when off."""
    delta = model.get("delta")
    if not t_min or t_min <= MIN_FLOOR_OFF or delta is None:
        return None
    sp = t_min - delta / 2
    if step and step > 0:
        sp = math.ceil(round(sp / step, 6)) * step
    return round(sp, 2)


def min_floor_limit(model: dict[str, Any], refs: list[Optional[float]], need_kw: list[float]) -> Optional[float]:
    """The minimum floor temperature above which the house gets warmer than
    wanted (as of 2026.11.45): a floor held at t gives off U x (t - ref) on
    average, the house needs `need_kw` (steady-state heat per hour, the
    house model) - above mean(ref) + mean(need) / U it gives more than the
    house loses. None without both models."""
    u = model.get("u")
    pairs = [(r, q) for r, q in zip(refs, need_kw) if r is not None and q is not None][:MIN_FLOOR_HOURS]
    if not u or not pairs:
        return None
    ref = sum(r for r, _ in pairs) / len(pairs)
    need = sum(q for _, q in pairs) / len(pairs)
    return round(ref + need / u, 1)


def compressor_running(hp_state: Optional[str], valve: Optional[str], p_th: Optional[float]) -> bool:
    """The compressor heats the floor right now (as of 2026.11.33): with a
    Qube device its status (heating or starting up, the valve not on hot
    water), without one the measured heat."""
    if hp_state is not None:
        return hp_state in HP_RUNNING and valve != VALVE_HOT_WATER
    return bool(p_th and p_th > 0.0)


def step_down(sp_new: Optional[float], sp_now: Optional[float], t_ret: Optional[float], running: bool,
              step: float) -> Optional[float]:
    """The return setpoint to send, lowered gently while the compressor runs
    (as of 2026.11.33, Timo): a big drop below the return made the heat pump
    switch off and start again instead of modulating down. Running and lower
    wanted: one step of the entity at a time, the next only once the return
    has come within RETURN_NEAR_C of the current setpoint, never below
    `sp_new`. Up, compressor off, or the return already near the new value
    (a cold start): straight to it."""
    if sp_new is None or sp_now is None or sp_new >= sp_now or not running or t_ret is None:
        return sp_new
    if t_ret <= sp_new + RETURN_NEAR_C:
        return sp_new
    if t_ret > sp_now + RETURN_NEAR_C:
        return sp_now
    return round(max(sp_new, sp_now - (step if step and step > 0 else 0.5)), 2)


# (as of 2026.11.70) the return setpoint follows the return while the compressor
# runs: measured on a Qube, it hardly modulates on its setpoint (3.3-3.7 kW
# either side of it) but switches off once the return is 0.4-2.2 degC above it
# (mostly ~1.3) and starts again after a ~12 minute pause - with the floor
# warming up during a run the return keeps rising, so a setpoint worked out
# for the floor at rest made it stop and start every 25 minutes. Kept at or
# just above the return it runs on until ESS Manager (or the thermostat) ends
# the heat demand; a stop anyway (`short_cycle`) raises the margin a step.
RETURN_MARGIN_MAX = 2.0


def follow_return(sp_goal: Optional[float], t_ret: Optional[float], margin: float, step: float,
                  lo: float, hi: float) -> Optional[float]:
    """The return setpoint while the compressor runs: the planned one, but
    never below the return plus `margin`, rounded up to the entity's step."""
    if sp_goal is None:
        return None
    if t_ret is None:
        return sp_goal
    st = step if step and step > 0 else 0.5
    need = math.ceil((t_ret + max(margin, 0.0)) / st - 1e-9) * st
    return round(min(max(sp_goal, need, lo), hi), 2)


def short_cycle(was_running: bool, running: bool, demand_on: Optional[bool], hp_state: Optional[str],
                valve: Optional[str]) -> bool:
    """The compressor stopped by itself: it ran, it doesn't now, the heat
    demand is still on and it's not hot water."""
    return bool(was_running and not running and demand_on and valve != VALVE_HOT_WATER
                and hp_state not in HP_HOT_WATER)


def next_margin(margin: float, short: bool, step: float) -> float:
    """The margin above the return after a run: a step more after a stop by
    itself (at most RETURN_MARGIN_MAX), half a step back after a run the
    heat demand ended (not below 0)."""
    st = step if step and step > 0 else 0.5
    if short:
        return round(min(margin + st, RETURN_MARGIN_MAX), 2)
    return round(max(margin - st / 2, 0.0), 2)


# (as of 2026.11.70) the safety net on the outcome: steering by the plan steps
# back to the setpoint stage (the thermostat switches) for the rest of the day
# when the room stays this far off the wanted temperature this long
NET_COLD_C, NET_COLD_S = 0.7, 2 * 3600
NET_WARM_C, NET_WARM_S = 1.2, 3 * 3600


def comfort_watch(bad: dict[str, Optional[float]], now_ts: float, room: Optional[float],
                  target: Optional[float]) -> tuple[dict[str, Optional[float]], Optional[str]]:
    """Since when the room is too cold / too warm, and which of the two has
    lasted too long ("cold" / "warm", None while it's fine)."""
    out = {"cold": bad.get("cold"), "warm": bad.get("warm")}
    if room is None or target is None:
        return out, None
    out["cold"] = (out["cold"] or now_ts) if target - room >= NET_COLD_C else None
    out["warm"] = (out["warm"] or now_ts) if room - target >= NET_WARM_C else None
    if out["cold"] is not None and now_ts - out["cold"] >= NET_COLD_S:
        return out, "cold"
    if out["warm"] is not None and now_ts - out["warm"] >= NET_WARM_S:
        return out, "warm"
    return out, None


# (as of 2026.12.10) after a change of the wanted temperature the room needs
# hours (cooling down: days) to follow - meanwhile neither the target's own
# correction nor the safety net counts: the room being off the new target then
# says nothing about the model. The change ends once the room is within
# LOW_ROOM_C of it, or at the latest when the model's first plan showed it there
# plus half the time it gave for that (at least 3 hours): a house the model is
# wrong about comes back under the safety net.
TRANSITION_C = 0.3
TRANSITION_MARGIN = 0.5
TRANSITION_MIN_S = 3 * 3600


def transition_step(tr: Optional[dict[str, Any]], stable: Optional[float], now_ts: float,
                    target: Optional[float], room: Optional[float]) -> tuple[Optional[dict[str, Any]], Optional[float], Optional[str]]:
    """One cycle: (the change under way or None, the last settled target, why a
    change just ended: "reached" / "deadline" / None)."""
    if target is None:
        return tr, stable, None
    if stable is None and tr is None:
        return None, target, None
    if tr is None and abs(target - stable) >= TRANSITION_C - 1e-9:
        tr = {"to": target, "from_c": stable, "since": now_ts, "deadline": None}
    elif tr is not None and abs(tr["to"] - target) > 1e-9:
        # changed again before the room got there: a new change from now on
        tr = {"to": target, "from_c": tr.get("from_c"), "since": now_ts, "deadline": None}
    if tr is None:
        return None, target, None
    if room is not None and abs(room - target) <= LOW_ROOM_C + 1e-6:
        return None, target, "reached"
    if tr.get("deadline") is not None and now_ts >= tr["deadline"]:
        return None, target, "deadline"
    return tr, stable, None


def transition_deadline(tr: dict[str, Any], hour0: int, temps: Sequence[float]) -> Optional[float]:
    """The latest end of a change from a plan made at hour0: the first hour its
    room is within LOW_ROOM_C of the new target, plus TRANSITION_MARGIN of the
    time since the change began (at least TRANSITION_MIN_S). None while the plan
    doesn't get there."""
    k = next((k for k, t in enumerate(temps) if t is not None and abs(t - tr["to"]) <= LOW_ROOM_C + 1e-6), None)
    if k is None:
        return None
    arrive = hour0 + (k + 1) * 3600
    return arrive + max(TRANSITION_MIN_S, TRANSITION_MARGIN * (arrive - float(tr["since"])))


def comfort_power(p_kw: float, room: Optional[float], target: Optional[float], p_min: float, p_max: float) -> float:
    """More power when the room lags the wanted temperature: from 0.2 degC
    too cold on, full power at COMFORT_BAND + 0.2 - a safety net for a
    floor that gives off less than learned."""
    p = min(max(p_kw, p_min), max(p_max, p_min))
    if room is None or target is None:
        return p
    gap = target - room - 0.2
    if gap > 0:
        p += gap / COMFORT_BAND * (max(p_max, p_min) - p_min)
    return round(min(p, max(p_max, p_min)), 3)


def control_step(
    st: dict[str, Any], now_ts: float, plan_kw: float, delivered_kw: float, room: Optional[float],
    target: Optional[float], p_min: float, p_max: float, floor_cold: bool = False, min_band: bool = False,
) -> dict[str, Any]:
    """Heat demand on/off and the target power, from the heat owed (plan -
    delivered, kWh) - `st` = {on, since, debt, last, hour} is kept by the
    caller. On: until the owed heat is delivered (at least MIN_RUN_S, earlier
    when the room is COMFORT_HARD too warm). Off: until the owed heat is
    worth half a minimum run (at least MIN_OFF_S, earlier when the room is
    COMFORT_HARD too cold). The room COMFORT_BAND off the wanted
    temperature switches regardless once the minimum time is over.
    (as of 2026.11.61) `floor_cold`: the measured floor below its minimum -
    on (after the minimum off time) and not off for "delivered" while it
    lasts; `min_band`: the minimum floor temperature asks for heat - the
    too-warm limits are MIN_FLOOR_COMFORT_BAND / _HARD then."""
    last = st.get("last") or now_ts
    dt = min(max(now_ts - last, 0.0), 300.0) / 3600.0
    cap = max(p_max, 1.0) * DEBT_CAP_H
    hour = int(now_ts // 3600)
    debt = float(st.get("debt") or 0.0)
    if st.get("hour") is not None and st["hour"] != hour:
        # the plan is worked out again every hour from what was delivered,
        # so only a small rest carries over (enough to gather a run)
        debt = min(max(debt, -p_min * 0.5), p_min * MIN_RUN_S / 3600 * max(1.0, START_DEBT_RUNS))
    debt = min(max(debt + (plan_kw - delivered_kw) * dt, -cap), cap)
    on = bool(st.get("on"))
    since = st.get("since") or now_ts
    elapsed = now_ts - since
    reason = "running" if on else "idle"
    warm = room is not None and target is not None and room - target
    band = MIN_FLOOR_COMFORT_BAND if min_band else COMFORT_BAND
    hard = MIN_FLOOR_COMFORT_HARD if min_band else COMFORT_HARD
    if on:
        if warm is not False and warm >= hard:
            on, reason = False, "too_warm"
        elif elapsed >= MIN_RUN_S and ((debt <= 0 and not floor_cold) or (warm is not False and warm >= band)):
            on, reason = False, "too_warm" if (warm is not False and warm >= band) else "delivered"
        elif floor_cold and debt <= 0:
            reason = "floor_cold"
    else:
        if warm is not False and -warm >= COMFORT_HARD and elapsed >= 300:
            on, reason = True, "too_cold"
        elif elapsed >= MIN_OFF_S and (warm is False or warm < band):
            if warm is not False and -warm >= COMFORT_BAND:
                on, reason = True, "too_cold"
            elif debt >= p_min * MIN_RUN_S / 3600 * START_DEBT_RUNS:
                on, reason = True, "heat_owed"
            elif warm is not False and -warm > LOW_ROOM_C + 1e-6 and debt >= LOW_ROOM_DEBT_KWH:
                on, reason = True, "heat_owed_low_room"
            elif floor_cold:
                on, reason = True, "floor_cold"
    if on != bool(st.get("on")):
        since = now_ts
    st.update({"on": on, "since": since, "debt": round(debt, 4), "last": now_ts, "hour": hour})
    p_target = min(max(plan_kw + max(debt, 0.0), p_min), max(p_max, p_min)) if on else 0.0
    return {"on": on, "p_target": round(p_target, 3), "reason": reason, "debt": round(debt, 3)}


def effective_stage(mode: str, emission_ok: bool, response_ok: bool, house_ok: bool, inputs_ok: bool) -> tuple[str, list[str]]:
    """The stage that may run for the chosen mode, and what a higher one waits for."""
    waiting: list[str] = []
    allowed = MODE_WATCH
    if not inputs_ok:
        waiting.append("inputs")
    elif not emission_ok:
        waiting.append("emission")
    else:
        allowed = MODE_SETPOINT
        if not response_ok:
            waiting.append("response")
        if not house_ok:
            waiting.append("house")
        if response_ok and house_ok:
            allowed = MODE_FULL
    order = {m: i for i, m in enumerate(MODES)}
    chosen = mode if mode in order else MODE_WATCH
    return (chosen if order[chosen] <= order[allowed] else allowed), waiting


class FloorRuntime:
    """What floor control keeps between cycles (stored)."""

    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []
        self.acc: Optional[dict[str, Any]] = None
        self.pump_since: Optional[float] = None
        self.heat_since: Optional[float] = None
        self.last_ts: Optional[float] = None
        self.model: dict[str, Any] = {}
        self.model_hour: Optional[int] = None
        self.ctl: dict[str, Any] = {}
        self.stage: str = MODE_WATCH
        self.setpoint_since: Optional[float] = None   # when ESS Manager started setting the return setpoint
        # (as of 2026.12.13) the response check passed: kept until floor control
        # is set to watch - in full the check has nothing to measure
        self.response_passed: Optional[dict[str, Any]] = None
        self.baseline_sp: Optional[float] = None      # the return setpoint before it took over
        self.last_sp: Optional[float] = None
        self.last_sp_ts: float = 0.0
        self.cold: bool = False                       # the measured floor below its minimum (2026.11.61)
        # (as of 2026.11.70) the floor-and-room model (house_rc) and what steering by it keeps
        self.rc: dict[str, Any] = {}                  # the last fit (house_rc.fit)
        self.rc_state: Optional[dict[str, float]] = None   # the observer: floor, room, sun
        self.rc_ts: Optional[float] = None
        self.rc_plan: Optional[dict[str, Any]] = None      # this hour's heat plan
        self.rc_offset: float = 0.0                   # the target's own correction
        self.rc_day: dict[str, Any] = {}              # today's room error while steering {d, sum, s}
        self.ret_margin: float = 0.0                  # the setpoint's margin above the return
        self.was_running: bool = False
        self.runs: dict[str, Any] = {}                # today's starts / stops by itself {d, starts, short}
        self.bad: dict[str, Optional[float]] = {}     # since when the room is far off the wanted (full)
        self.fallback_until: Optional[float] = None   # full steps back to the setpoint stage until then
        # (as of 2026.12.10) a change of the wanted temperature under way, and the last settled one
        self.transition: Optional[dict[str, Any]] = None
        self.stable_target: Optional[float] = None

    def as_store(self) -> dict[str, Any]:
        return {"records": self.records, "model": self.model, "ctl": self.ctl, "stage": self.stage,
                "setpoint_since": self.setpoint_since, "response_passed": self.response_passed,
                "baseline_sp": self.baseline_sp,
                "rc": self.rc, "rc_state": self.rc_state, "rc_ts": self.rc_ts, "rc_offset": self.rc_offset,
                "rc_day": self.rc_day, "ret_margin": self.ret_margin, "runs": self.runs,
                "fallback_until": self.fallback_until, "transition": self.transition,
                "stable_target": self.stable_target}

    def restore(self, data: Optional[dict[str, Any]]) -> None:
        if not data:
            return
        self.records = list(data.get("records") or [])
        self.model = dict(data.get("model") or {})
        self.ctl = dict(data.get("ctl") or {})
        self.stage = data.get("stage") if data.get("stage") in MODES else MODE_WATCH
        self.setpoint_since = data.get("setpoint_since")
        self.response_passed = dict(data["response_passed"]) if data.get("response_passed") else None
        self.baseline_sp = data.get("baseline_sp")
        self.rc = dict(data.get("rc") or {})
        self.rc_state = data.get("rc_state") or None
        self.rc_ts = data.get("rc_ts")
        self.rc_offset = float(data.get("rc_offset") or 0.0)
        self.rc_day = dict(data.get("rc_day") or {})
        self.ret_margin = float(data.get("ret_margin") or 0.0)
        self.runs = dict(data.get("runs") or {})
        self.fallback_until = data.get("fallback_until")
        self.transition = dict(data["transition"]) if data.get("transition") else None
        self.stable_target = data.get("stable_target")

    # -- the measurements ------------------------------------------------------------
    def sample(self, now_ts: float, r: dict[str, Optional[float]], p_target: Optional[float], plan_kw: Optional[float],
               cooling: bool = False) -> None:
        """One cycle's readings (pump %, t_sup, t_ret, t_room, t_slab, p_th kW,
        sp, demand) into the hour's record; a finished hour into self.records.
        While the heat pump cools nothing is learned (no running hours, no
        heat), and neither while its heat demand is off (as of 2026.10.38:
        then it makes hot water - the pump can run, the heat isn't the
        floor's)."""
        hour = int(now_ts // 3600) * 3600
        dt = min(max(now_ts - self.last_ts, 0.0), 300.0) if self.last_ts is not None else 0.0
        self.last_ts = now_ts
        if self.acc is not None and self.acc["h"] != hour:
            self._finish()
        if self.acc is None:
            self.acc = {"h": hour, "run_s": 0.0, "all_s": 0.0, "th_kwh": 0.0, "plan_kwh": 0.0}
        a = self.acc
        pump = r.get("pump")
        # the heat pump's own status and three-way valve (as of 2026.11.13,
        # None without a Qube device): hot water isn't the floor's heat, and
        # neither its start-up nor the waits after reaching the return setpoint
        # (heat demand stays on) are running for the floor
        hp_state, valve = r.get("hp_state"), r.get("valve")
        hot_water = valve == VALVE_HOT_WATER or hp_state in HP_HOT_WATER
        not_floor = cooling or r.get("demand") is False or hot_water
        running = pump is not None and pump >= PUMP_RUNNING_PCT and not not_floor
        heating = hp_state is None or hp_state == HP_HEATING
        if running and heating:
            self.heat_since = self.heat_since or now_ts
        else:
            self.heat_since = None
        if hp_state is not None:
            if hot_water:
                a["dhw_s"] = a.get("dhw_s", 0.0) + dt
            elif hp_state == HP_HEATING and not cooling:
                a["heat_s"] = a.get("heat_s", 0.0) + dt
        if not_floor:
            r = {**r, "p_th": None}
        if cooling:
            plan_kw = None
            p_target = None
        if running:
            self.pump_since = self.pump_since or now_ts
        else:
            self.pump_since = None
        a["all_s"] += dt
        if r.get("p_th") is not None:
            a["th_kwh"] += max(r["p_th"], 0.0) * dt / 3600
        if plan_kw is not None:
            a["plan_kwh"] += max(plan_kw, 0.0) * dt / 3600
        if r.get("sp") is not None:
            a["sp_sum"] = a.get("sp_sum", 0.0) + r["sp"] * dt
            a["sp_s"] = a.get("sp_s", 0.0) + dt
        if r.get("t_room") is not None:
            a["room_sum"] = a.get("room_sum", 0.0) + r["t_room"] * dt
            a["room_s"] = a.get("room_s", 0.0) + dt
        if r.get("t_slab") is not None:
            a["slab_all_sum"] = a.get("slab_all_sum", 0.0) + r["t_slab"] * dt
            a["slab_all_s"] = a.get("slab_all_s", 0.0) + dt
        settled = running and now_ts - self.pump_since >= SETTLE_S and heating and (
            hp_state is None or now_ts - self.heat_since >= HEAT_SETTLE_S)
        if settled and all(r.get(k) is not None for k in ("t_sup", "t_ret", "p_th")):
            a["run_s"] += dt
            for k in ("t_sup", "t_ret", "p_th", "t_room", "t_slab"):
                if r.get(k) is not None:
                    a[k + "_sum"] = a.get(k + "_sum", 0.0) + r[k] * dt
                    a[k + "_n"] = a.get(k + "_n", 0.0) + dt
            if p_target:
                a["pt_sum"] = a.get("pt_sum", 0.0) + p_target * dt
                a["pt_s"] = a.get("pt_s", 0.0) + dt

    def _finish(self) -> None:
        a = self.acc
        self.acc = None
        if not a or a["all_s"] < 600:
            return
        rec: dict[str, Any] = {"h": a["h"], "run_s": round(a["run_s"]), "th_kwh": round(a["th_kwh"], 3),
                               "plan_kwh": round(a["plan_kwh"], 3)}
        for k in ("t_sup", "t_ret", "p_th", "t_room", "t_slab"):
            if a.get(k + "_n"):
                rec[k] = round(a[k + "_sum"] / a[k + "_n"], 3)
        if a.get("sp_s"):
            rec["sp"] = round(a["sp_sum"] / a["sp_s"], 2)
        if a.get("room_s"):
            rec["room"] = round(a["room_sum"] / a["room_s"], 2)
        if a.get("slab_all_s"):
            rec["slab"] = round(a["slab_all_sum"] / a["slab_all_s"], 2)
        if a.get("pt_s"):
            rec["p_target"] = round(a["pt_sum"] / a["pt_s"], 3)
        for k in ("heat_s", "dhw_s"):
            if k in a:
                rec[k] = round(a[k])
        self.records.append(rec)
        self.records = self.records[-RECORD_HOURS:]

    def refit(self, now_ts: float) -> None:
        """The floor's emission, again every hour."""
        hour = int(now_ts // 3600)
        if self.model_hour == hour and self.model:
            return
        self.model = fit_models(self.records)
        self.model_hour = hour

    def cop_ratio(self, heat_hist: dict[str, float]) -> float:
        """Thermal / electric kWh over the hours both are known."""
        th = el = 0.0
        for r in self.records:
            e = heat_hist.get(str(int(r["h"])))
            if e and e > 0.1 and r.get("th_kwh", 0) > 0.2:
                th += r["th_kwh"]
                el += e
        return round(th / el, 2) if el > 1.0 and 1.0 < th / el < 8.0 else DEFAULT_COP
