"""The house as a floor and a room (as of 2026.11.70): floor control's own
model, learned from the house's hourly data, and the heat plan it steers by.

Two temperatures - the floor (Tf, the screed and the water in it) and the
room (Tr) - and the heat into the floor (q, thermal kW):

    Cf dTf/dt = q - Uf (Tf - Tr)
    Cr dTr/dt = Uf (Tf - Tr) - Ua (Tr - To) + ks sun_f + c0

To the outdoor temperature, the sun (the solar production per hour, kWh -
the panels see what the windows see; sun_f = through a first-order filter of
tau_s hours: the sun on the floor comes in late) and what the house gains of
its own (c0: people, appliances - on average). Seven parameters, fitted on
24-hour stretches of the house's measured hours: each stretch starts from
the measured room, the floor warmed up on the 48 hours before it, then the
model runs free on the measured heat and weather and is scored on the
measured room. Checked on the last CHECK_DAYS days it never saw (`check`).

The plan (`plan`): the heat per hour of the next hours that keeps the room
closest to its wanted temperature - the model is linear in the heat, so one
free run and one unit response give every hour's effect - within the heat
pump's limits, smooth from hour to hour, and gentle at night (heat at night
costs a little, so warming up after a night setback starts as late and as
softly as the house allows). Solved as a small bounded least-squares
problem by coordinate descent.

Pure Python (no numpy - not every Home Assistant has it): the daily fit runs
on a worker thread.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Optional, Sequence

HOUR = 3600
NAMES = ("Cf", "Cr", "Uf", "Ua", "ks", "c0", "tau_s")
START = (20.0, 5.0, 2.0, 0.07, 0.5, 0.0, 2.0)
LOWER = (2.0, 1.0, 0.2, 0.01, 0.0, -2.0, 0.2)
UPPER = (200.0, 50.0, 10.0, 0.5, 3.0, 3.0, 12.0)
SUB = 4                 # quarter-hour steps
WARM_H = 48             # the floor warmed up on the hours before a stretch
HORIZON_H = 24          # a stretch runs free this long
EVERY_H = 6             # a stretch starts every 6 hours
CHECK_DAYS = 7          # the newest days only for the check
CHECK_H = 6             # the check: the room 6 hours ahead ...
CHECK_MAE_C = 0.15      # ... within this on average
MIN_STRETCHES = 40      # at least this many stretches to fit on
MIN_CHECK = 8           # and to check on
COOL_KWH = 0.2          # an hour with more cooling than this: not heating, left out
LOOKBACK_DAYS = 60
MAX_ITER = 25


def _sun_filter(sun: Sequence[float], tau: float) -> list[float]:
    a = math.exp(-1.0 / max(tau, 0.05))
    out, acc = [], 0.0
    for v in sun:
        acc = a * acc + (1 - a) * (v or 0.0)
        out.append(acc)
    return out


def _step(p: Sequence[float], tf: float, tr: float, q: float, to: float, s: float, sub: int = SUB) -> tuple[float, float]:
    """One hour (in `sub` steps) of the model."""
    cf, cr, uf, ua, ks, c0 = p[0], p[1], p[2], p[3], p[4], p[5]
    dt = 1.0 / sub
    for _ in range(sub):
        flow = uf * (tf - tr)
        tf += dt / cf * (q - flow)
        tr += dt / cr * (flow - ua * (tr - to) + ks * s + c0)
    return tf, tr


def run(p: Sequence[float], tf: float, tr: float, q: Sequence[float], to: Sequence[float],
        sun_f: Sequence[float]) -> tuple[list[float], float, float]:
    """The room's mean per hour (start and end of the hour averaged) over the
    hours given, and the state after them."""
    out = []
    for qi, ti, si in zip(q, to, sun_f):
        tf2, tr2 = _step(p, tf, tr, qi, ti, si)
        out.append((tr + tr2) / 2)
        tf, tr = tf2, tr2
    return out, tf, tr


# -- the data -------------------------------------------------------------------
def series(indoor: Mapping[int, float], outdoor: Mapping[int, float], heat_th: Mapping[int, float],
           sun: Optional[Mapping[int, float]], cool: Optional[Mapping[int, float]], end: int,
           days: int = LOOKBACK_DAYS) -> dict[str, Any]:
    """Hourly columns from `end - days` to `end` (epoch, end not included)."""
    start = (int(end) - days * 86400) // HOUR * HOUR
    hours = list(range(start, int(end), HOUR))
    def col(m, h, default=None):
        v = (m or {}).get(h)
        return float(v) if v is not None else default
    return {
        "start": start,
        "tr": [col(indoor, h) for h in hours],
        "to": [col(outdoor, h) for h in hours],
        "q": [col(heat_th, h) for h in hours],
        "sun": [col(sun, h, 0.0) for h in hours],
        "cool": [col(cool, h, 0.0) for h in hours],
    }


def stretches(d: dict[str, Any], first: int = 0, last: Optional[int] = None,
              horizon: int = HORIZON_H) -> list[int]:
    """The hours a stretch can start: complete data from WARM_H before to
    `horizon` after, no cooling."""
    n = len(d["tr"])
    last = n if last is None else last
    out = []
    for i in range(max(first, WARM_H), min(last, n - horizon) + 1, 1):
        if (d["start"] + i * HOUR) % (EVERY_H * HOUR):
            continue
        sl = range(i - WARM_H, i + horizon)
        if any(d["tr"][j] is None or d["to"][j] is None or d["q"][j] is None for j in sl):
            continue
        if any((d["cool"][j] or 0.0) > COOL_KWH for j in sl):
            continue
        out.append(i)
    return out


def _stretch(p: Sequence[float], d: dict[str, Any], i0: int, sun_f: Sequence[float], horizon: int) -> list[float]:
    """One stretch: the floor warmed up on the measured room, then free."""
    tf = d["tr"][i0 - WARM_H] + d["q"][i0 - WARM_H] / p[2]
    for j in range(i0 - WARM_H, i0):
        tf, _ = _step(p, tf, d["tr"][j], d["q"][j], d["to"][j], sun_f[j])
    pred, _, _ = run(p, tf, d["tr"][i0], d["q"][i0:i0 + horizon], d["to"][i0:i0 + horizon], sun_f[i0:i0 + horizon])
    return [a - b for a, b in zip(pred, d["tr"][i0:i0 + horizon])]


def residuals(p: Sequence[float], d: dict[str, Any], starts: Sequence[int], horizon: int = HORIZON_H) -> list[float]:
    sun_f = _sun_filter(d["sun"], p[6])
    out: list[float] = []
    for i0 in starts:
        out.extend(_stretch(p, d, i0, sun_f, horizon))
    return out


def _solve(a: list[list[float]], b: list[float]) -> Optional[list[float]]:
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for c in range(n):
        piv = max(range(c, n), key=lambda r: abs(m[r][c]))
        if abs(m[piv][c]) < 1e-12:
            return None
        m[c], m[piv] = m[piv], m[c]
        for r in range(n):
            if r != c:
                f = m[r][c] / m[c][c]
                if f:
                    for k in range(c, n + 1):
                        m[r][k] -= f * m[c][k]
    return [m[i][n] / m[i][i] for i in range(n)]


def _clip(p: Sequence[float]) -> list[float]:
    return [min(max(v, lo), hi) for v, lo, hi in zip(p, LOWER, UPPER)]


def fit_params(d: dict[str, Any], starts: Sequence[int], x0: Sequence[float] = START,
               max_iter: int = MAX_ITER) -> tuple[list[float], float]:
    """Levenberg-Marquardt on the stretches' room errors, within the bounds."""
    p = _clip(x0)
    r = residuals(p, d, starts)
    cost = sum(v * v for v in r)
    lam = 1e-2
    for _ in range(max_iter):
        # the Jacobian by forward differences, relative to each parameter's size
        jac = []
        for k in range(len(p)):
            h = max(abs(p[k]) * 1e-3, 1e-4)
            pk = list(p)
            pk[k] += h
            rk = residuals(pk, d, starts)
            jac.append([(a - b) / h for a, b in zip(rk, r)])
        n = len(p)
        jtj = [[sum(x * y for x, y in zip(jac[i], jac[j])) for j in range(n)] for i in range(n)]
        jtr = [sum(x * y for x, y in zip(jac[i], r)) for i in range(n)]
        improved = False
        for _try in range(8):
            a = [[jtj[i][j] + (lam * jtj[i][i] if i == j else 0.0) for j in range(n)] for i in range(n)]
            step = _solve(a, [-v for v in jtr])
            if step is None:
                lam *= 10
                continue
            pn = _clip([v + s for v, s in zip(p, step)])
            rn = residuals(pn, d, starts)
            cn = sum(v * v for v in rn)
            if cn < cost:
                rel = (cost - cn) / max(cost, 1e-12)
                p, r, cost = pn, rn, cn
                lam = max(lam / 3, 1e-7)
                improved = True
                break
            lam *= 4
        if not improved or rel < 1e-5:
            break
    return p, cost


def fit(indoor: Mapping[int, float], outdoor: Mapping[int, float], heat_th: Mapping[int, float],
        sun: Optional[Mapping[int, float]], cool: Optional[Mapping[int, float]], end: int,
        x0: Optional[Sequence[float]] = None) -> dict[str, Any]:
    """The model from the house's hours up to `end`: fitted on all but the
    last CHECK_DAYS days, checked on those (the room CHECK_H hours ahead and
    24 hours ahead), then fitted again on everything from there. `ok` = good
    enough for floor control to steer by."""
    d = series(indoor, outdoor, heat_th, sun, cool, end)
    n = len(d["tr"])
    split = n - CHECK_DAYS * 24
    train = stretches(d, last=split - HORIZON_H)
    check = stretches(d, first=split, horizon=CHECK_H)
    out: dict[str, Any] = {"ok": False, "n": len(train), "n_check": len(check), "params": None, "check": None,
                           "reason": None, "fitted_until": int(end)}
    if len(train) < MIN_STRETCHES:
        out["reason"] = "too_few_hours"
        return out
    p, cost = fit_params(d, train, x0 or START)
    if len(check) >= MIN_CHECK:
        r6 = residuals(p, d, check, CHECK_H)
        mae6 = sum(abs(v) for v in r6) / len(r6)
        out["check"] = {"mae_6h_c": round(mae6, 3), "bias_c": round(sum(r6) / len(r6), 3), "n": len(check)}
        if mae6 > CHECK_MAE_C:
            out["reason"] = "check_failed"
    else:
        out["reason"] = "too_few_check_hours"
    allp = stretches(d)
    p2, cost2 = fit_params(d, allp, p, max_iter=8)
    r = residuals(p2, d, allp)
    out["rmse_24h_c"] = round(math.sqrt(sum(v * v for v in r) / len(r)), 3) if r else None
    out["params"] = {k: round(v, 5) for k, v in zip(NAMES, p2)}
    out["ok"] = out["reason"] is None
    return out


def params_of(model: Optional[Mapping[str, Any]]) -> Optional[list[float]]:
    pr = (model or {}).get("params")
    return [float(pr[k]) for k in NAMES] if pr else None


# -- every cycle ----------------------------------------------------------------
OBS_ROOM = 0.07         # per minute: the room estimate pulled to the measurement
OBS_FLOOR = 0.1         # ... and the floor estimate moved with the same difference (a floor
                        # the model sees too warm is set right within hours, not days)


def observe(p: Sequence[float], state: Optional[dict[str, float]], dt_s: float, q: float, to: Optional[float],
            sun: Optional[float], room: Optional[float]) -> dict[str, float]:
    """The floor and room as the model sees them, moved on by `dt_s` seconds
    of heat `q` and nudged to the measured room (a Luenberger observer: the
    room 7 %, the floor 2 % of the difference per minute)."""
    cf, cr, uf, ua, ks, c0, tau_s = p
    if not state or room is not None and abs(state.get("tr", room) - room) > 3.0:
        tr0 = room if room is not None else 20.0
        return {"tf": tr0 + max(q, 0.0) / uf, "tr": tr0, "sun_f": sun or 0.0}
    tf, tr, sf = state["tf"], state["tr"], state.get("sun_f", 0.0)
    h = min(max(dt_s, 0.0), 900.0) / HOUR
    if h > 0 and to is not None:
        sf += (1 - math.exp(-h / max(tau_s, 0.05))) * ((sun or 0.0) - sf)
        steps = max(1, int(math.ceil(h * SUB)))
        for _ in range(steps):
            flow = uf * (tf - tr)
            tf += h / steps / cf * (q - flow)
            tr += h / steps / cr * (flow - ua * (tr - to) + ks * sf + c0)
    if room is not None and h > 0:
        k = min(h * 60, 1.0)
        err = room - tr
        tr += (1 - (1 - OBS_ROOM) ** k) * err
        tf += (1 - (1 - OBS_FLOOR) ** k) * err
    return {"tf": round(tf, 4), "tr": round(tr, 4), "sun_f": round(sf, 4)}


PLAN_HOURS = 30
SMOOTH = 0.3            # (kW per hour)^2 against degC^2: the plan doesn't jump
NIGHT_WEIGHT = 0.5      # the room at night counts half
NIGHT_HEAT = 0.0        # extra cost of heat at night (0: the smoothing already spreads the warming-up; more made mornings cold in the replay)


def plan(p: Sequence[float], state: Mapping[str, float], to: Sequence[Optional[float]], sun: Sequence[Optional[float]],
         target: Sequence[float], night: Sequence[bool], q_lo: Sequence[float], q_hi: float,
         iters: int = 300) -> Optional[dict[str, Any]]:
    """The heat per hour (thermal kW) of the next hours keeping the room
    nearest `target` (see the module's text). None without weather."""
    n = min(len(to), len(sun), len(target), len(night), len(q_lo), PLAN_HOURS)
    if n < 2 or any(t is None for t in to[:n]):
        return None
    tau_s = p[6]
    a = math.exp(-1.0 / max(tau_s, 0.05))
    sf, sun_f = state.get("sun_f", 0.0), []
    for v in sun[:n]:
        sf = a * sf + (1 - a) * (v or 0.0)
        sun_f.append(sf)
    tos = [float(t) for t in to[:n]]
    base, _, _ = run(p, state["tf"], state["tr"], [0.0] * n, tos, sun_f)
    # the room's answer to one kW in the first hour (the model is linear in q)
    pulse, _, _ = run(p, state["tf"], state["tr"], [1.0] + [0.0] * (n - 1), tos, sun_f)
    resp = [x - y for x, y in zip(pulse, base)]
    w = [NIGHT_WEIGHT if night[i] else 1.0 for i in range(n)]
    # H = G'WG + SMOOTH D'D + NIGHT_HEAT diag(night); g = G'W(base - target)
    hm = [[0.0] * n for _ in range(n)]
    g = [0.0] * n
    for i in range(n):
        e = base[i] - target[i]
        for k in range(i + 1):
            gik = resp[i - k]
            g[k] += w[i] * gik * e
            for m in range(k, i + 1):
                v = w[i] * gik * resp[i - m]
                hm[k][m] += v
    for k in range(n):
        for m in range(k):
            hm[k][m] = hm[m][k]
    for k in range(n - 1):
        hm[k][k] += SMOOTH
        hm[k + 1][k + 1] += SMOOTH
        hm[k][k + 1] -= SMOOTH
        hm[k + 1][k] -= SMOOTH
    for k in range(n):
        if night[k]:
            hm[k][k] += NIGHT_HEAT
    lo = [min(max(float(v), 0.0), q_hi) for v in q_lo[:n]]
    q = [min(max(0.5, lo[k]), q_hi) for k in range(n)]
    for _ in range(iters):
        moved = 0.0
        for k in range(n):
            if hm[k][k] <= 1e-12:
                continue
            grad = g[k] + sum(hm[k][m] * q[m] for m in range(n))
            new = min(max(q[k] - grad / hm[k][k], lo[k]), q_hi)
            moved = max(moved, abs(new - q[k]))
            q[k] = new
        if moved < 1e-5:
            break
    temps, _, _ = run(p, state["tf"], state["tr"], q, tos, sun_f)
    return {"q": [round(v, 3) for v in q], "temps": [round(t, 3) for t in temps]}


# -- the wanted temperature's own correction -------------------------------------
OFFSET_MAX = 0.3
OFFSET_GAIN = 0.5
OFFSET_STEP = 0.05      # (as of 2026.12.11) at most this much a day


def next_offset(offset: float, day_error: Optional[float]) -> float:
    """The plan's target correction after a day of steering (as of
    2026.11.70): the room's mean error over the day's hours, half of it
    taken off (too warm -> aim lower), at most OFFSET_MAX either way. As of
    2026.12.11 one day moves it at most OFFSET_STEP: a single odd day (heat
    under the room sensor, a full house) hardly shifts it, an error that
    stays is still taken off within a few days."""
    if day_error is None:
        return offset
    step = min(max(-OFFSET_GAIN * day_error, -OFFSET_STEP), OFFSET_STEP)
    return round(min(max(offset + step, -OFFSET_MAX), OFFSET_MAX), 3)
