"""A forecast of the electricity price after the known prices (as of
2026.12.16) - pure Python.

Day-ahead prices are known up to midnight, or the midnight after it once
they're published around 13:00. A price forecast (price_source.py, chosen in
Configure) says what is expected after that: a table, `columns` (names) with
`rows` (lists), per quarter the start, the expected price with its low and
high side (the band), and the real price where the source already knows it.

**The same price as the price sensor.** One source gives the bare market
price, another includes VAT or a fee, so the two can't be compared as they
are. The forecast source also gives the real prices of the known quarters:
next to the price sensor's own prices for the same quarters they give the
line sensor = a x source + b (`fit`). Only with a line that fits is the
forecast used; without one it's left out.

**Joined to the last known price.** The level of a forecast is less certain
than its shape, and the last known hour says a lot about the hours right
after it. The forecast is therefore moved to that hour's price, and the
shift fades out (`JOIN_HOURS`).

**For the plans** (`cheap`, `limit`): what buying later is expected to
cost - the cheapest hours after the known prices, before the energy is
needed. Selling, the reserve and the hard minimum never use a forecast.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone, tzinfo
from typing import Any, Callable, Optional

from . import price_schedule
from .price_incl import fit_line

UNIT = 900
JOIN_HOURS = 12.0         # how fast the shift to the last known hour fades out
MAX_AGE_HOURS = 30.0      # a forecast made longer ago isn't used
MARGIN = 0.01             # waiting has to save at least this (per kWh)
CHEAP_QUARTERS = 24       # "a cheap moment" = the 6 cheapest hours
CHEAP_WINDOW = 96         # ... of the 24 hours after the known prices
MIN_WINDOW = 80           # quarters of them needed
FIT_MIN = 24              # quarters next to each other needed for a line
FIT_SPREAD = 0.02         # with less between cheapest and dearest a and b can't be told apart
FIT_RMS = 0.004           # how close the line has to fit
FIT_A = (0.8, 1.6)
KEEP_RUNS = 60            # forecasts kept for a later check (hour means)

START, KNOWN = "time_utc", "known_market_price"
EXPECTED = ("forecast_p50", "forecast_p10", "forecast_p90")   # the price, its low and high side
MADE = "forecast_made_at_utc"


def _num(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _epoch(value: Any, tz: Optional[tzinfo]) -> Optional[int]:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=tz or timezone.utc)
    return int(value.timestamp())


def read(table: Any, tz: Optional[tzinfo]) -> dict[str, Any]:
    """{made (epoch or None), points {quarter start: (known, price, low,
    high)}} from the table; no points when it isn't one."""
    out: dict[str, Any] = {"made": None, "points": {}}
    if not hasattr(table, "get"):
        return out
    out["made"] = _epoch(table.get(MADE), timezone.utc)
    rows, columns = table.get("rows"), table.get("columns")
    if not isinstance(rows, (list, tuple)) or not isinstance(columns, (list, tuple)):
        return out
    for row in rows:
        if not isinstance(row, (list, tuple)):
            continue
        item = dict(zip(columns, row))
        start, known = _epoch(item.get(START), tz), _num(item.get(KNOWN))
        price, low, high = (_num(item.get(k)) for k in EXPECTED)
        if start is not None and start % UNIT == 0 and (known is not None or price is not None):
            out["points"][start] = (known, price, low, high)
    return out


def fit(pairs: list[tuple[float, float]], before: Optional[dict[str, float]] = None) -> tuple[Optional[dict[str, float]], str]:
    """The line price sensor = a x source + b from (source, sensor) pairs of
    the same quarters, and the reason: `ready`, `kept` (the line from before
    still fits, while there's too little difference between the prices for a
    new one), `learning` (too few quarters or too flat) or `mismatch`."""
    n = len(pairs)
    if n < FIT_MIN:
        return before, "kept" if before else "learning"
    line = fit_line([[0.0, x, y] for x, y in pairs])
    if line is None or line["spread"] < FIT_SPREAD:
        if before is None:
            return None, "learning"
        off = math.sqrt(sum((y - before["a"] * x - before["b"]) ** 2 for x, y in pairs) / n)
        return (before, "kept") if off <= FIT_RMS else (None, "learning")
    if line["rms"] > FIT_RMS or not FIT_A[0] <= line["a"] <= FIT_A[1]:
        # a price sensor with hourly prices next to quarters: the hours' means
        hours = [pairs[i:i + 4] for i in range(0, n - n % 4, 4)]
        means = [[0.0, sum(p[0] for p in h) / 4, sum(p[1] for p in h) / 4] for h in hours]
        line = fit_line(means)
        if (line is None or line["spread"] < FIT_SPREAD or line["rms"] > FIT_RMS
                or not FIT_A[0] <= line["a"] <= FIT_A[1]):
            return None, "mismatch"
    return {"a": round(line["a"], 5), "b": round(line["b"], 5), "rms": round(line["rms"], 5), "n": n}, "ready"


def cheap(buy: list[float]) -> Optional[float]:
    """What buying in the 24 hours after the known prices is expected to
    cost: its 6 cheapest hours, plus the margin. None with too few hours."""
    window = buy[:CHEAP_WINDOW]
    if len(window) < MIN_WINDOW:
        return None
    return sum(sorted(window)[:CHEAP_QUARTERS]) / CHEAP_QUARTERS + MARGIN


def limit(buy: list[float], night: float) -> Callable[[int, int], float]:
    """At most what a quarter before the end of the known prices may cost for
    energy needed `after` quarters later, `count` quarters of charging: the
    cheapest `count` (at least an hour) expected before then plus the margin,
    never more than `night`, the estimate for the night after the known prices
    (price_reference) - so a forecast makes a charge wait for a cheaper
    moment, but a dear forecast never makes the plans buy more now. Within an
    hour, or past the forecast: `night`."""
    def of(after: int, count: int) -> float:
        window = buy[:after]
        if len(window) < 4 or len(window) < min(after, MIN_WINDOW):
            return night
        n = min(max(count, 4), len(window))
        return min(night, sum(sorted(window)[:n]) / n + MARGIN)
    return of


class PriceForecast:
    """The forecast of this cycle, the line to the price sensor's prices, and
    the last forecasts for a later check of how good they were."""

    def __init__(self) -> None:
        self.line: Optional[dict[str, float]] = None
        self.runs: dict[str, dict[str, Any]] = {}   # made -> {start, hours: [[price, low, high]]}
        self.status = "off"
        self.made: Optional[int] = None
        self.start = 0                      # epoch of the first quarter after the sensor's prices
        self.price: list[float] = []        # as the price sensor would give it
        self.low: list[Optional[float]] = []
        self.high: list[Optional[float]] = []
        self.published: list[bool] = []     # the source already has the real price
        self.shift = 0.0
        self.table: dict[str, Any] = {}     # the last one fetched
        self.fetched_at = 0.0               # the last try, also when it failed
        self.error: Optional[str] = None
        self.failing_since: Optional[float] = None   # no usable data since (2026.12.20)
        self.known: dict[int, float] = {}   # the source's real prices of the last days, kept
        self.schedule: dict[str, Any] = {}  # when it's fetched next, and why (2026.12.21)

    # -- storage -----------------------------------------------------------
    def as_store(self) -> dict[str, Any]:
        return {"line": self.line, "runs": self.runs, "table": self.table, "fetched_at": self.fetched_at,
                "failing_since": self.failing_since, "known": {str(t): v for t, v in self.known.items()}}

    def restore(self, data: Any) -> None:
        if not isinstance(data, dict):
            return
        line = data.get("line")
        self.line = line if isinstance(line, dict) and _num(line.get("a")) and _num(line.get("b")) is not None else None
        self.table = data["table"] if isinstance(data.get("table"), dict) else {}
        self.fetched_at = _num(data.get("fetched_at")) or 0.0
        self.failing_since = _num(data.get("failing_since"))
        known = data.get("known")
        self.known = {int(t): float(v) for t, v in known.items() if _num(v) is not None} if isinstance(known, dict) else {}
        runs = data.get("runs")
        self.runs = {k: v for k, v in runs.items() if isinstance(v, dict)} if isinstance(runs, dict) else {}

    def _keep(self, made: int, points: dict[int, tuple]) -> bool:
        """The first sight of a forecast, as hour means in the source's own
        prices (later the source replaces quarters by their real price)."""
        key = datetime.fromtimestamp(made, timezone.utc).isoformat()
        if key in self.runs:
            return False
        hours: dict[int, list[tuple]] = {}
        for t, (_, price, low, high) in points.items():
            if price is not None:
                hours.setdefault(t - t % 3600, []).append((price, low, high))
        if not hours:
            return False
        first = min(hours)
        rows: list[Optional[list[Optional[float]]]] = []
        for t in range(first, max(hours) + 1, 3600):
            q = hours.get(t)
            rows.append([None if any(v[i] is None for v in q) else round(sum(v[i] for v in q) / len(q), 4)
                         for i in range(3)] if q else None)
        self.runs[key] = {"start": first, "hours": rows}
        for old in sorted(self.runs)[:-KEEP_RUNS]:
            del self.runs[old]
        return True

    # -- fetching (as of 2026.12.20) ---------------------------------------------
    def take(self, table: Any, now_ts: float, tz: Optional[tzinfo]) -> None:
        """A fetched table takes the place of the last one. ValueError when it
        can't be used: unreadable (then the last one stays), or its forecast is
        too old (its real prices do count)."""
        feed = read(table, tz)
        if not feed["points"]:
            raise ValueError("the answer has no prices that can be read")
        self.table = table
        self.known.update({t: p[0] for t, p in feed["points"].items() if p[0] is not None})
        self.known = {t: v for t, v in self.known.items() if t >= now_ts - 2 * 86400}
        made = feed["made"]
        if made is None or now_ts - made > MAX_AGE_HOURS * 3600:
            when = "unknown" if made is None else datetime.fromtimestamp(made, tz or timezone.utc).strftime("%Y-%m-%d %H:%M")
            raise ValueError(f"the forecast isn't renewed (made: {when})")

    def fetch_result(self, now_ts: float, error: Optional[str]) -> None:
        """Note how the last fetch went, and since when it fails."""
        self.error = error
        self.failing_since = None if error is None else self.failing_since or now_ts

    def fetch_due(self, now: datetime, has_prices: bool, offset: int) -> bool:
        """Whether to fetch now (as of 2026.12.21) - price_schedule.py. The
        usual times come from the forecasts kept in `runs`."""
        seen = [t for t in (_epoch(k, timezone.utc) for k in self.runs) if t is not None]
        times = price_schedule.learned(seen, now)
        plan = price_schedule.plan(
            now, self.fetched_at, _epoch(self.table.get(MADE), timezone.utc), times, has_prices=has_prices,
            has_tomorrow=all(t in self.known for t in price_schedule.tomorrow(now)),
            failed=self.error is not None or self.failing_since is not None, offset=offset)
        self.schedule = {
            "usual_times": [f"{m // 60:02d}:{m % 60:02d}" for m in times], "waiting": plan["waiting"], "offset": offset,
            "next": datetime.fromtimestamp(plan["next"], now.tzinfo).isoformat() if self.fetched_at else None}
        return now.timestamp() >= plan["next"]

    def bare(self, values: Optional[list[float]]) -> Optional[list[float]]:
        """The price sensor's prices as the source would give them (the line
        the other way); None without the line."""
        if not values or self.line is None:
            return None
        return [round((float(v) - self.line["b"]) / self.line["a"], 5) for v in values]

    # -- the reserve for the price sensor (as of 2026.12.19) --------------------
    def real_day(self, start: int, units: int, tz: Optional[tzinfo], bare: bool = False) -> Optional[list[float]]:
        """The source's real, published prices of a whole day (`units`
        quarters from `start`) as the price sensor would give them; None when
        one is missing - an expected price is never used - or when the line to
        the price sensor isn't known or its prices didn't match. `bare`: the
        source's own prices (as of 2026.12.20, when it's the price source)."""
        if units <= 0 or (self.line is None and not bare):
            return None
        points = read(self.table, tz)["points"]
        known = [points.get(start + i * UNIT, (None,))[0] for i in range(units)]
        known = [self.known.get(start + i * UNIT) if v is None else v for i, v in enumerate(known)]
        if any(v is None for v in known):
            return None
        if bare:
            return [round(v, 5) for v in known]
        return [round(self.line["a"] * v + self.line["b"], 5) for v in known]

    # -- every cycle ---------------------------------------------------------
    def update(self, table: Any, prices: list[float], midnight: int, now_ts: float, tz: Optional[tzinfo],
               sensor: Optional[list[Optional[float]]] = None, bare: bool = False) -> bool:
        """Work out the prices after `prices` (this cycle's, from `midnight`
        on). `sensor`: the price sensor's own prices for the line, None where
        it has none (left out: `prices`). `bare`: the prices are the source's
        own, the line is only for the sensor as a backup. True when there's
        something new to store."""
        self.price, self.low, self.high, self.published, self.shift = [], [], [], [], 0.0
        self.start = midnight + len(prices) * UNIT
        feed = read(table, tz)
        points = feed["points"]
        self.made = feed["made"]
        if not points:
            self.status = "no_data"
            return False
        if self.made is None or not -3600 <= now_ts - self.made <= MAX_AGE_HOURS * 3600:
            self.status = "too_old"
            return False
        changed = self._keep(self.made, points)
        # the source's real prices next to the sensor's own
        pairs = [(points[t][0], float(p)) for i, p in enumerate(prices if sensor is None else sensor)
                 if p is not None and (t := midnight + i * UNIT) in points and points[t][0] is not None]
        line, reason = fit(pairs, self.line)
        if line != self.line and (line is None or self.line is None or reason == "ready"):
            changed = True
            self.line = line
        if line is None and not bare:
            self.status = reason
            return changed
        a, b = (1.0, 0.0) if bare or line is None else (line["a"], line["b"])
        # the last known hour: the sensor's, or the source's own when that
        # already has later prices
        last = [float(p) for p in prices[-4:]]
        join: Optional[int] = None
        t = self.start
        while t in points:
            known, price, low, high = points[t]
            if known is not None and join is None:
                value = a * known + b
                last = (last + [value])[-4:]
                self.price.append(round(value, 5))
                self.low.append(None)
                self.high.append(None)
                self.published.append(True)
            else:
                if price is None:
                    break
                if join is None:
                    join = t
                    first = [points[t + k * UNIT][1] for k in range(4)
                             if t + k * UNIT in points and points[t + k * UNIT][1] is not None]
                    if last and first:
                        self.shift = sum(last) / len(last) - (a * sum(first) / len(first) + b)
                move = b + self.shift * math.exp(-(t - join) / 3600 / JOIN_HOURS)
                self.price.append(round(a * price + move, 5))
                self.low.append(None if low is None else round(a * low + move, 5))
                self.high.append(None if high is None else round(a * high + move, 5))
                self.published.append(False)
            t += UNIT
        self.status = "ready" if self.price else "no_data"
        return changed

    # -- the attribute (the price card) and the diagnostics --------------------
    def attribute(self, buy_of: Callable[[list[Optional[float]]], list[Optional[float]]], units: int) -> dict[str, Any]:
        """The first `units` quarters after the known prices: sell and buy
        price, and the band of both."""
        def cut(values: list) -> list:
            return values[:max(units, 0)]
        return {
            "status": self.status,
            "made": None if self.made is None else datetime.fromtimestamp(self.made, timezone.utc).isoformat(),
            "line": self.line,
            "price": cut(self.price), "low": cut(self.low), "high": cut(self.high),
            "buy": cut(buy_of(self.price)), "buy_low": cut(buy_of(self.low)), "buy_high": cut(buy_of(self.high)),
        }

    def as_diag(self) -> dict[str, Any]:
        return {"status": self.status, "error": self.error, "fetched_at": self.fetched_at, "schedule": self.schedule,
                "failing_since": self.failing_since, "known": len(self.known), "line": self.line,
                "shift": round(self.shift, 5), "quarters": len(self.price), "published": sum(self.published), "runs": self.runs}
