"""A forecast of the electricity price after the known prices (as of
2026.12.16) - pure Python.

Day-ahead prices are known up to midnight, or the midnight after it once
they're published around 13:00. A price forecast sensor (any source, chosen
in Configure) says what is expected after that. What it gives is read as:

- a table: `columns` (names) with `rows` (lists), or
- a list of dicts in `forecast` (or `prices`),

with per quarter or hour a start (`time_utc`, `start`, `time` or
`time_local`), the expected price, optionally its low and high side (the
band), and the real price where the source already knows it. See FIELDS.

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

FIELDS = {
    "start": ("time_utc", "start", "time", "datetime", "period_start", "time_local"),
    "known": ("known_market_price", "known_price", "known"),
    "price": ("forecast_p50", "expected_price", "expected", "p50", "price", "value"),
    "low": ("forecast_p10", "low", "p10"),
    "high": ("forecast_p90", "high", "p90"),
}
MADE = ("forecast_made_at_utc", "forecast_made_at", "made_at")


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


def read(attrs: Any, tz: Optional[tzinfo]) -> dict[str, Any]:
    """{made (epoch or None), points {quarter start: (known, price, low,
    high)}} from the sensor's attributes; no points when it has no table."""
    out: dict[str, Any] = {"made": None, "points": {}}
    if not hasattr(attrs, "get"):
        return out
    for key in MADE:
        out["made"] = _epoch(attrs.get(key), timezone.utc)
        if out["made"] is not None:
            break
    rows, columns = attrs.get("rows"), attrs.get("columns")
    items: list[dict] = []
    if isinstance(rows, (list, tuple)) and isinstance(columns, (list, tuple)):
        items = [dict(zip(columns, r)) for r in rows if isinstance(r, (list, tuple))]
    else:
        for key in ("forecast", "prices"):
            if isinstance(attrs.get(key), (list, tuple)):
                items = [r for r in attrs[key] if isinstance(r, dict)]
                break
    found: list[tuple[int, tuple]] = []
    for item in items:
        def pick(field: str) -> Any:
            return next((item[k] for k in FIELDS[field] if item.get(k) is not None), None)
        start = _epoch(pick("start"), tz)
        known, price = _num(pick("known")), _num(pick("price"))
        if start is None or start % UNIT or (known is None and price is None):
            continue
        found.append((start, (known, price, _num(pick("low")), _num(pick("high")))))
    found.sort(key=lambda f: f[0])
    steps = [b[0] - a[0] for a, b in zip(found, found[1:]) if b[0] > a[0]]
    each = max(min(min(steps), 3600) // UNIT, 1) if steps else 1
    for start, values in found:
        for k in range(each):
            out["points"][start + k * UNIT] = values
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
        self._feed: dict[str, Any] = {"made": None, "points": {}}   # the last one read

    # -- storage -----------------------------------------------------------
    def as_store(self) -> dict[str, Any]:
        return {"line": self.line, "runs": self.runs}

    def restore(self, data: Any) -> None:
        if not isinstance(data, dict):
            return
        line = data.get("line")
        self.line = line if isinstance(line, dict) and _num(line.get("a")) and _num(line.get("b")) is not None else None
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

    # -- every cycle ---------------------------------------------------------
    def update(self, attrs: Any, prices: list[float], midnight: int, now_ts: float, tz: Optional[tzinfo]) -> bool:
        """Work out the prices after `prices` (the price sensor's, from
        `midnight` on). True when there's something new to store."""
        self.price, self.low, self.high, self.published, self.shift = [], [], [], [], 0.0
        self.start = midnight + len(prices) * UNIT
        # a sensor that has nothing for a while (a failed fetch): the last one read
        feed = read(attrs, tz)
        if feed["points"]:
            self._feed = feed
        else:
            feed = self._feed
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
        pairs = [(points[t][0], float(p)) for i, p in enumerate(prices)
                 if (t := midnight + i * UNIT) in points and points[t][0] is not None]
        line, reason = fit(pairs, self.line)
        if line != self.line and (line is None or self.line is None or reason == "ready"):
            changed = True
            self.line = line
        if line is None:
            self.status = reason
            return changed
        a, b = line["a"], line["b"]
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
        return {"status": self.status, "line": self.line, "shift": round(self.shift, 5), "quarters": len(self.price),
                "published": sum(self.published), "runs": self.runs}
