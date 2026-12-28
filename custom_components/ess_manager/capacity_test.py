"""The yearly capacity test (as of 2026.12.25) - pure Python, no Home Assistant.

A battery that ages holds less than its SOC sensor (a SmartShunt counts with
a fixed capacity) thinks: it can be really empty at a SOC of, say, 8 %. Once a
year ESS Manager can measure where empty is: on a sunny day it sells the
battery empty at a steady power in the early morning, until the lowest cell
reaches the set voltage, and the sun fills it again the same day.

It's off unless switched on, and it always asks first.

- Due: once per calendar year. From 1 January it's due again and waits for the
  first day that suits (usually in spring). Skipped or no such day: it stays due.
- A day suits when, at the moment the battery is empty, the house needs
  nothing from it any more (the emergency reserve asked for is 0, on a careful
  solar forecast), the sun fills it to the maximum SOC the same day, selling
  pays at least what the solar power it takes would have brought in, the
  battery was full shortly before (so its SOC is right) and no charge from the
  grid or price spike sale is planned around it.
- The outcome isn't added up anywhere, the SOC is converted: with empty at
  e %, SOC' = (SOC - e) / (100 - e) and the capacity is (100 - e) % of what it
  was. 100 % stays 100 %, so every limit keeps its meaning.
"""
from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, timedelta
from typing import Any, Optional

from . import reserve, units
from .forecasting import is_night_hour

HOUR_S = 3600
QUARTER_S = 900

DEFAULT_CUTOFF_V = 2.5
STOP_ABOVE_CUTOFF_V = 0.3       # the stop voltage proposed for a cut-off voltage
MIN_ABOVE_CUTOFF_V = 0.1        # closer than this is refused
DEFAULT_POWER_KW = 4.0

DAYS_AHEAD = 5
FIRST_HOUR, LAST_HOUR = 5, 12   # the battery is empty between these local hours
END_MARGIN_S = 1800             # after the hour the reserve is 0 (an aged battery is empty earlier)
EARLIEST_START_HOUR = 20        # the evening before
NEED_TOLERANCE_KWH = 0.1
DEFAULT_NEED_HOURS = 12         # with the emergency reserve off
CAREFUL_SUN = 0.8               # of the forecast, where it has no low side of its own
FULL_SOC = 99.0
FULL_WITHIN_S = 36 * HOUR_S
LATE_S = 2 * HOUR_S             # empty this much later than planned is still fine
SKIP_DAYS = 7
ASK_FROM_HOUR, ASK_UNTIL_HOUR = 8, 22

# while it runs
TAPER_V = 0.15                  # less power from this far above the stop voltage
MIN_FACTOR = 0.3
BELOW_S = 90                    # this long at or below the stop voltage: empty
SENSOR_LOST_S = 60
SENSOR_STALE_S = 900
GAP_S = 900
WEAK_SHARE, WEAK_S = 0.25, 600
REFILL_S = 6 * HOUR_S           # the first sun into the battery, the house from the grid
MIN_CELL_V, MAX_CELL_V = 1.0, 5.0

# the outcome
FIRST_STRANGE = 20.0            # % - a first test above this is repeated before it counts
RISE_STRANGE, DROP_STRANGE = 10.0, 5.0
SAME_AGAIN = 4.0
UNDO_S = 7 * 86400
MESSAGE_S = 2 * 86400
CHECK_PCT = 30.0                # SOC % given before the SmartShunt's change is judged
CHECK_MIN_STEP = 4.0

ASK, ALLOW, SKIP, STOP, ADJUSTED, UNDO, HIDE, SHOW = "ask", "allow", "skip", "stop", "adjusted", "undo", "hide", "show"
ACTIONS = (ALLOW, SKIP, STOP, ADJUSTED, UNDO, HIDE, SHOW)


# -- the conversion ---------------------------------------------------------------------
def convert_soc(soc: float, empty: Optional[float]) -> float:
    """The SOC counted from where the battery is really empty."""
    if not empty:
        return soc
    return max((soc - empty) / (100.0 - empty) * 100.0, 0.0)


def convert_capacity(capacity_kwh: float, empty: Optional[float]) -> float:
    return round(capacity_kwh * (100.0 - empty) / 100.0, 2) if empty else capacity_kwh


def stop_allowed(stop_v: float, cutoff_v: float) -> bool:
    return stop_v >= cutoff_v + MIN_ABOVE_CUTOFF_V - 1e-9


# -- a day that suits ---------------------------------------------------------------------
def careful_net(net: Sequence[float], sun: Sequence[Optional[float]], low: Optional[Sequence[Optional[float]]]) -> list[float]:
    """Solar minus usage per hour on the low side of the solar forecast."""
    out = []
    for h, value in enumerate(net):
        mid = float(sun[h] or 0.0) if h < len(sun) else 0.0
        lo = low[h] if low is not None and h < len(low) else None
        lo = CAREFUL_SUN * mid if lo is None else min(float(lo), mid)
        out.append(float(value or 0.0) - mid + lo)
    return out


def candidate(day: date, inp: dict[str, Any]) -> dict[str, Any]:
    """How `day` suits the test. `inp`: now, cur_unit, net / low (kWh per hour
    from this hour on), levels (the expected level at the end of each hour),
    level_now, capacity, high (kWh at the maximum SOC), sell (price per
    quarter from today's midnight), power, night_power (the night limit or
    None), max_charge, house_ce, house_de, ce, de, reserve_hours, full_at,
    busy (what's planned from the grid or for a spike: [(start, stop)]).
    Every check is True, False or None (not known yet)."""
    now: datetime = inp["now"]
    hour0 = now.replace(minute=0, second=0, microsecond=0)
    base = int(hour0.timestamp())
    now_ts = int(now.timestamp())
    net, low = inp["net"], inp["low"]
    out: dict[str, Any] = {"day": day.isoformat(), "start": None, "end": None, "full": None, "sun": False,
                           "reserve": False, "price": None, "charged": False, "free": True, "late": False, "gain": None}

    def local(ts: float) -> datetime:
        return units.shift(hour0, timedelta(seconds=ts - base))

    # empty at the first hour the house needs nothing from it any more
    uses = [reserve._use(v, inp["house_ce"], inp["house_de"]) for v in low]
    span = int(inp.get("reserve_hours") or 0) or DEFAULT_NEED_HOURS
    end = None
    for h in range(len(net)):
        at = local(base + h * HOUR_S)
        if at.date() != day or not FIRST_HOUR <= at.hour <= LAST_HOUR:
            continue
        if h + min(span, DEFAULT_NEED_HOURS) <= len(net) and reserve._need(uses[h:h + span]) <= NEED_TOLERANCE_KWH:
            end = base + h * HOUR_S + END_MARGIN_S
            break
    if end is None:
        return out
    out["reserve"] = True

    # the start: as much earlier as the battery needs at this power
    levels = inp["levels"]

    def level_at(ts: float) -> float:
        if ts <= now_ts:
            return inp["level_now"]
        i = int((ts - base) // HOUR_S)
        if i >= len(levels):
            return levels[-1]
        t0, v0 = (now_ts, inp["level_now"]) if i == 0 else (base + i * HOUR_S, levels[i - 1])
        t1 = base + (i + 1) * HOUR_S
        return min(max(v0 + (levels[i] - v0) * (ts - t0) / max(t1 - t0, 1), 0.0), inp["capacity"])

    def power_at(ts: float) -> float:
        p = inp["power"]
        if inp.get("night_power") is not None and is_night_hour(local(ts).hour):
            p = min(p, max(float(inp["night_power"]), 0.1))
        return p

    first = int(units.shift(units.local_midnight(local(end)), timedelta(hours=EARLIEST_START_HOUR - 24)).timestamp())
    first = max(first, now_ts)
    end = max(end, now_ts)
    planned = end
    t, energy, start = end, 0.0, None
    while t > first:
        step = min(QUARTER_S, t - first)
        t -= step
        energy += power_at(t) * step / HOUR_S
        if energy >= level_at(t):
            start = t
            break
    if start is None:
        start = first
        missing = level_at(first) - energy
        while missing > 0 and end < first + 2 * 86400:   # empty later than planned
            missing -= power_at(end) * QUARTER_S / HOUR_S
            end += QUARTER_S
        out["late"] = end - planned > LATE_S
    out["start"], out["end"] = int(start), int(end)

    # the sun fills it again, the same day
    level = peak = bought = weighted = 0.0
    prices, first_unit = inp["sell"], inp["cur_unit"] - (now_ts - base) // QUARTER_S

    def price(ts: float) -> Optional[float]:
        u = int(first_unit + (ts - base) // QUARTER_S)
        return float(prices[u]) if 0 <= u < len(prices) else None

    ts, known = end, True
    while (ts - base) // HOUR_S < len(net) and local(ts).date() == day:
        v = float(net[int((ts - base) // HOUR_S)] or 0.0)
        delta = min(v * inp["house_ce"], inp["max_charge"]) if v > 0 else v / inp["house_de"]
        delta *= QUARTER_S / HOUR_S
        p = price(ts)
        if delta > 0 and level < inp["capacity"]:
            known = known and p is not None
            bought += delta
            weighted += delta * max(p or 0.0, 0.0)
        level = max(level + delta, 0.0)
        peak = max(peak, level)
        ts += QUARTER_S
        if level >= inp["high"]:
            out["full"] = ts
            break
    out["sun"] = peak >= inp["high"]
    out["peak_percent"] = round(peak / inp["capacity"] * 100) if inp["capacity"] else None

    # what's sold against the solar power that goes into the battery instead of to the grid
    sold = income = 0.0
    ts = start
    while ts < end:
        step = min(QUARTER_S, end - ts)
        p = price(ts)
        known = known and p is not None
        house = max(-float(net[min(int((ts - base) // HOUR_S), len(net) - 1)] or 0.0), 0.0)
        extra = max(power_at(ts) * inp["de"] - house, 0.0) * step / HOUR_S
        sold += extra
        income += extra * (p or 0.0)
        ts += step
    if known and sold > 0 and bought > 0:
        lost = sold / inp["de"] / inp["ce"] * (weighted / bought)
        out["gain"] = round(income - lost, 2)
        out["price"] = income >= lost
    full_at = inp.get("full_at")
    out["charged"] = bool(full_at) and start - full_at <= FULL_WITHIN_S
    until = out["full"] or end
    out["free"] = not any(a < until and b > now_ts for a, b in inp.get("busy") or [])
    return out


def suits(c: dict[str, Any]) -> bool:
    """Every check is known and good."""
    return bool(c["start"] is not None and c["reserve"] and c["sun"] and c["price"] and c["charged"] and c["free"]
                and not c["late"])


def why_not(c: dict[str, Any]) -> str:
    """The first check that isn't good."""
    if c["late"] and (c.get("peak_percent") or 0) >= 90:     # the sun itself was fine
        return "late"
    return next((key for key in ("sun", "reserve", "free", "charged", "price") if not c[key]), "late")


def overlay(levels: Sequence[float], inp: dict[str, Any], start: float, end: float) -> list[float]:
    """The expected level with the test in it: down to empty between start and
    end, then what the sun brings until it's back on the forecast."""
    base = int(inp["now"].replace(minute=0, second=0, microsecond=0).timestamp())
    now_ts = inp["now"].timestamp()
    out: list[float] = []
    level: Optional[float] = None
    before, from_level, back = inp["level_now"], None, False
    for h, value in enumerate(levels):
        t0, t1 = max(base + h * HOUR_S, now_ts), base + (h + 1) * HOUR_S
        if t1 <= start or back:
            out.append(value)       # not yet, or back where it would have been
            before = value
            continue
        if from_level is None:
            share = max(start - t0, 0.0) / max(t1 - t0, 1.0)
            from_level = before + (value - before) * share
        if t1 < end:
            out.append(round(from_level * (end - t1) / max(end - start, 1.0), 2))
            continue
        v = float(inp["net"][h] or 0.0) if h < len(inp["net"]) else 0.0
        delta = min(v * inp["house_ce"], inp["max_charge"]) if v > 0 else v / inp["house_de"]
        delta *= (t1 - max(t0, end)) / HOUR_S
        level = min(max((level or 0.0) + delta, 0.0), inp["capacity"])
        back = level >= value
        out.append(round(min(level, value), 2))
    return out


# -- the test itself ------------------------------------------------------------------------
class CapacityTest:
    """What's known about the yearly test, and the test while it runs."""

    def __init__(self) -> None:
        self.on = False                                 # the switch
        self.empty: Optional[float] = None              # the SOC sensor's % where the battery is empty
        self.settle: Optional[float] = None             # the same, right after the SmartShunt was changed
        self.last: Optional[dict[str, Any]] = None      # the last test that counts
        self.odd: Optional[dict[str, Any]] = None       # a strange outcome, to be repeated
        self.undo: Optional[dict[str, Any]] = None
        self.check: Optional[dict[str, Any]] = None     # does the SmartShunt count with the new capacity?
        self.show: Optional[str] = None                 # the outcome on the card: "result" / "adjusted" / "mismatch"
        self.message: Optional[dict[str, Any]] = None   # not started / stopped early, and why
        self.asked: Optional[str] = None                # the day asked about on the phone
        self.allowed: Optional[str] = None              # the day it may run
        self.start: Optional[int] = None                # when it starts on that day
        self.skip_until: Optional[str] = None
        self.full_at: Optional[int] = None              # when the battery was last full
        self.phase: Optional[str] = None                # "running" / "refill"
        self.run: dict[str, Any] = {}
        self.found: Optional[dict[str, Any]] = None     # the day it's looking at (not stored)
        self.outbox: list[dict[str, Any]] = []

    _STORED = ("empty", "settle", "last", "odd", "undo", "check", "show", "message", "asked", "allowed", "start",
               "skip_until", "full_at", "phase", "run")

    def as_store(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in self._STORED}

    def restore(self, data: Any) -> None:
        for key in self._STORED:
            if isinstance(data, dict) and data.get(key) is not None:
                setattr(self, key, data[key])

    # -- the conversion --
    def soc(self, raw: float) -> float:
        return convert_soc(raw, self.empty or self.settle)

    def capacity(self, set_kwh: float) -> float:
        return convert_capacity(set_kwh, self.empty)

    # -- state --
    @property
    def running(self) -> bool:
        return self.phase == "running"

    @property
    def busy(self) -> bool:
        return self.phase is not None

    def due(self, now: datetime) -> bool:
        """Once a calendar year: again from 1 January."""
        if self.odd is not None or not self.last:
            return True
        return datetime.fromtimestamp(self.last["at"], now.tzinfo).year < now.year

    def note_soc(self, raw: float, now: datetime) -> None:
        if raw >= FULL_SOC:
            self.full_at = int(now.timestamp())
            self.settle = None
            if self.check and not self.check.get("full"):
                self.check["full"] = True

    def _forget_day(self) -> None:
        self.allowed = self.start = None

    def _say(self, kind: str, **values: Any) -> None:
        self.outbox.append({"kind": kind, **values})

    # -- the buttons --
    def allow(self, day: Optional[str] = None) -> bool:
        """Permission for the day that's asked about - only that day."""
        found = self.found
        if not self.on or self.busy or not found or found.get("state") != "possible" or (day and day != found["day"]):
            return False
        self.allowed, self.start = found["day"], found["start"]
        self.message = None
        found["state"] = "allowed"
        return True

    def skip(self, now: datetime, day: Optional[str] = None) -> bool:
        if self.busy or (day and self.found and day != self.found["day"]):
            return False
        self._forget_day()
        self.skip_until = (now.date() + timedelta(days=SKIP_DAYS)).isoformat()
        self.found = None
        return True

    def stop(self, now: datetime, reason: str = "user") -> bool:
        if not self.running:
            return False
        self._end(now, reason)
        self.skip_until = (now.date() + timedelta(days=SKIP_DAYS if reason == "user" else 1)).isoformat()
        return True

    def adjusted(self, set_kwh: float, raw: Optional[float], now: datetime) -> Optional[float]:
        """The SmartShunt was set to the real capacity: the conversion goes off
        and the Battery capacity setting gets the measured value (returned)."""
        if not self.empty or self.busy:
            return None
        e = self.empty
        self.undo = {"capacity": set_kwh, "empty": e, "until": int(now.timestamp()) + UNDO_S}
        # until the next full charge it's not certain what its SOC does after
        # the change: counted on the careful side, with 100 % it's right again
        self.settle = None if raw is not None and raw >= FULL_SOC else e
        self.empty = None
        per_pct = (self.last or {}).get("per_pct")
        self.check = ({"ratio": round(1 - e / 100, 4), "per_pct": per_pct, "full": self.settle is None, "kwh": 0.0, "pct": 0.0}
                      if per_pct and e >= CHECK_MIN_STEP else None)
        self.show = "adjusted"
        return round(set_kwh * (100.0 - e) / 100.0, 1)

    def undone(self, now: datetime) -> Optional[float]:
        """Back to how it was before the button; returns the capacity to set."""
        undo = self.undo
        if not undo or now.timestamp() > undo["until"] or self.busy:
            return None
        self.empty, self.settle, self.check, self.undo = undo["empty"], None, None, None
        self.show = "result"
        return undo["capacity"]

    def hide(self) -> None:
        self.show = self.message = None

    def show_again(self) -> bool:
        """The last outcome back on the card (and its SmartShunt button)."""
        if not self.last:
            return False
        self.message = None
        self.show = "adjusted" if self.undo and not self.empty else "result"
        return True

    # -- looking for a day --
    def look(self, inp: Optional[dict[str, Any]], now: datetime, blocked: Optional[str] = None) -> bool:
        """One cycle while nothing runs; True when the test starts now. `inp`
        is candidate()'s, None while it's off; `blocked`: why it can't run
        now (Automatic control off, a sensor without a value)."""
        now_ts = int(now.timestamp())
        if self.message and now_ts - self.message["at"] > MESSAGE_S:
            self.message = None
        self.found = None
        if not self.on or inp is None or not self.due(now):
            self._forget_day()
            return False
        today = now.date()
        if self.allowed:
            day = date.fromisoformat(self.allowed)
            c = candidate(day, inp)
            if c["start"] is not None and (self.start is None or now_ts < self.start):
                self.start = c["start"]
            start = self.start
            if day < today or start is None or now_ts - start > HOUR_S:
                self._not_started(now, "late")
                return False
            if now_ts >= start:
                if blocked or not suits(c):
                    self._not_started(now, blocked or why_not(c))
                    return False
                self.allowed = self.start = None
                self.message = self.show = None
                self.phase = "running"
                hours = max((c["end"] - now_ts) / HOUR_S, 0.5)
                self.run = {"start": now_ts, "end": c["end"], "last": now_ts, "soc0": None, "soc": None, "v": None,
                            "kwh": 0.0, "factor": 1.0, "below": None, "lost": None, "weak": None, "hard": 0,
                            "until": int(now_ts + (hours * 1.5 + 1) * HOUR_S), "refill_ok": True}
                return True
            self.found = {**c, "state": "allowed", "start": start}
            return False
        for d in range(DAYS_AHEAD + 1):
            day = today + timedelta(days=d)
            if self.skip_until and day.isoformat() < self.skip_until:
                continue
            c = candidate(day, inp)
            if not (c["reserve"] and c["sun"] and c["free"]) or c["price"] is False or c["late"]:
                continue
            if d == 0 and c["start"] <= now_ts + QUARTER_S:
                continue
            if d <= 1 and suits(c):
                self.found = {**c, "state": "possible"}
                if self.asked != c["day"] and ASK_FROM_HOUR <= now.hour < ASK_UNTIL_HOUR:
                    self.asked = c["day"]
                    self._say(ASK, day=c["day"], start=c["start"], end=c["end"], gain=c["gain"])
            elif d >= 1:
                self.found = {**c, "state": "maybe"}
            else:
                continue
            break
        return False

    def _not_started(self, now: datetime, reason: str) -> None:
        self._forget_day()
        self.message = {"kind": "not_started", "reason": reason, "at": int(now.timestamp())}
        self.skip_until = (now.date() + timedelta(days=1)).isoformat()
        self._say("not_started", reason=reason)

    # -- while it runs --
    def sample(self, now: datetime, cell_v: Optional[float], reported_at: Optional[float], raw_soc: Optional[float],
               discharge_w: Optional[float], power_kw: float, stop_v: float, cutoff_v: float) -> bool:
        """One reading; True while it goes on."""
        if not self.running:
            return False
        run, now_ts = self.run, int(now.timestamp())
        gap = now_ts - run["last"]
        if gap > GAP_S:
            return self._abort(now, "gap")
        run["last"] = now_ts
        if raw_soc is not None:
            if run["soc0"] is None:
                run["soc0"] = raw_soc
            run["soc"] = raw_soc
        if discharge_w is not None:
            run["kwh"] = round(run["kwh"] + max(discharge_w, 0.0) * gap / 3.6e6, 4)
        stale = reported_at is not None and now_ts - reported_at > SENSOR_STALE_S
        if cell_v is None or not MIN_CELL_V <= cell_v <= MAX_CELL_V or stale or raw_soc is None or discharge_w is None:
            run["lost"] = run["lost"] or now_ts
            return True if now_ts - run["lost"] < SENSOR_LOST_S else self._abort(now, "sensor")
        run["lost"] = None
        run["v"] = round(cell_v, 3)
        # halfway to the cut-off voltage: enough, whatever the power
        run["hard"] = run["hard"] + 1 if cell_v <= (stop_v + cutoff_v) / 2 else 0
        if cell_v <= stop_v:
            run["below"] = run["below"] or now_ts
            run["factor"] = MIN_FACTOR
            if now_ts - run["below"] >= BELOW_S or run["hard"] >= 2:
                return self._finish(now, raw_soc)
        else:
            run["below"] = None
            if cell_v < stop_v + TAPER_V:
                run["factor"] = min(run["factor"], max(round((cell_v - stop_v) / TAPER_V, 1), MIN_FACTOR))
        if raw_soc <= 0:
            return self._finish(now, 0.0)
        if discharge_w < WEAK_SHARE * power_kw * run["factor"] * 1000:
            run["weak"] = run["weak"] or now_ts
            if now_ts - run["weak"] >= WEAK_S:
                return self._abort(now, "no_power")
        else:
            run["weak"] = None
        if now_ts >= run["until"]:
            return self._abort(now, "too_long")
        return True

    def target_kw(self, power_kw: float) -> float:
        """What the battery gives now: lower near the end, where the voltage
        sags under the load."""
        return power_kw * float(self.run.get("factor") or 1.0)

    def _abort(self, now: datetime, reason: str) -> bool:
        self._end(now, reason)
        self.skip_until = (now.date() + timedelta(days=1)).isoformat()
        self._say("stopped", reason=reason)
        return False

    def _end(self, now: datetime, reason: Optional[str]) -> None:
        # the first sun into the battery - only when the house needs nothing kept for a power cut now
        refill = self.run.get("refill_ok") and reason not in ("control_off", "switched_off", "update_failed", "gap")
        self.phase = "refill" if refill else None
        self.run = {"until": int(now.timestamp()) + REFILL_S} if refill else {}
        self._forget_day()
        if reason and reason != "switched_off":
            self.message = {"kind": "stopped", "reason": reason, "at": int(now.timestamp())}

    def _finish(self, now: datetime, raw_soc: float) -> bool:
        run = self.run
        e = round(max(raw_soc, 0.0), 1)
        given = (run["soc0"] or 0.0) - e
        result = {"at": int(now.timestamp()), "empty": e,
                  "per_pct": round(run["kwh"] / given, 4) if given >= CHECK_PCT and run["kwh"] > 0 else None}
        before = self.empty or 0.0
        strange = e > FIRST_STRANGE if not self.last else e > before + RISE_STRANGE or e < before - DROP_STRANGE
        if strange and self.odd is not None and abs(self.odd["empty"] - e) <= SAME_AGAIN:
            strange = False
        if strange:
            self.odd = result
            self.skip_until = (now.date() + timedelta(days=1)).isoformat()
            self._say("odd", empty=e)
        else:
            self.odd = None
            self.last = result
            self.empty = e if e >= 0.5 else None
            self.settle = self.undo = self.check = None
            self.skip_until = None
            self._say("result", empty=e)
        self.show = "result"
        self._end(now, None)
        return False

    def refill(self, now: datetime, level_kwh: float, enough_kwh: float) -> bool:
        """After the test: True while the sun goes into the battery first and
        the house comes from the grid."""
        if self.phase != "refill":
            return False
        if level_kwh >= enough_kwh or now.timestamp() >= self.run.get("until", 0):
            self.phase, self.run = None, {}
            return False
        return True

    # -- for the card --
    def attribute(self, now: datetime, set_kwh: float, raw: Optional[float], missing: Optional[str],
                  stop_v: float) -> dict[str, Any]:
        now_ts = int(now.timestamp())
        found = self.found or {}
        out: dict[str, Any] = {
            "on": self.on,
            "missing": missing,             # the sensor (or control) it can't do without
            "due": self.due(now),
            "state": self.phase or found.get("state"),
            "last": self.last,
            "empty_percent": self.empty,
            "settling_percent": self.settle,
            "set_capacity_kwh": set_kwh,
            "raw_soc_percent": raw,
            "show": self.show,
            "message": self.message,
            "undo_until": self.undo["until"] if self.undo and self.undo["until"] > now_ts else None,
        }
        if self.show == "result" and self.odd is not None:
            out["odd_percent"] = self.odd["empty"]
        if found:
            out.update({k: found[k] for k in ("day", "start", "end", "sun", "reserve", "price", "charged", "gain")})
        if self.running:
            run = self.run
            out.update({"start": run["start"], "end": run["end"], "cell_v": run["v"], "stop_v": stop_v, "soc": run["soc"],
                        "progress": round(min(max(1 - run["soc"] / run["soc0"], 0.0), 1.0), 3)
                        if run["soc0"] and run["soc"] is not None else 0.0})
        return out

    # -- after the SmartShunt was changed --
    def check_step(self, kwh: float, pct: float) -> None:
        """What the battery gave and how far the SOC went down for it, since
        the last cycle: with the new capacity set it's less per %."""
        c = self.check
        if not c or not c.get("full") or kwh <= 0 or pct < 0:
            return
        c["kwh"], c["pct"] = round(c["kwh"] + kwh, 4), round(c["pct"] + pct, 3)
        if c["pct"] < CHECK_PCT:
            return
        ratio = c["kwh"] / c["pct"] / c["per_pct"]
        self.check = None
        if (1 + c["ratio"]) / 2 < ratio <= 1.08:
            self.show = "mismatch"
            self._say("mismatch")
