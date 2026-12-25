"""The draft plan after the known prices (as of 2026.12.18) - pure Python.

With a price forecast (price_forecast.py) the same planner that makes the low
charge plan also works out what it would probably do after the known prices, to
the end of the third day: charging, and the house from the grid. It's only
shown (the price card, the battery card) - nothing is steered with it, and the
real plan is made before it and doesn't know it. No sales and no price
spikes: those depend on exact prices too much.

Shown in whole hours, the forecast isn't better than that. What it said is
kept per day next to what was really planned once the prices were in
(`Log`), to see how often it was right.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Callable, Iterable, Optional

CHARGE, GRID = "charge", "grid"
SIGN = {CHARGE: "c", GRID: "g"}
KEEP_DAYS = 60


def hours_of(units: dict[int, str]) -> dict[int, str]:
    """{hour (unit // 4): kind} of the planned quarters {unit: kind}: an hour
    counts with at least half of it planned; a run too short for that counts
    in the hour it starts. A charge goes before the house from the grid."""
    out: dict[int, str] = {}
    for kind in (GRID, CHARGE):
        run: list[int] = []
        mine = sorted(u for u, k in units.items() if k == kind)
        for u in mine + [None]:
            if run and (u is None or u != run[-1] + 1):
                per: dict[int, int] = {}
                for v in run:
                    per[v // 4] = per.get(v // 4, 0) + 1
                for h in [h for h, c in per.items() if c >= 2] or [run[0] // 4]:
                    out[h] = kind
                run = []
            if u is not None:
                run.append(u)
    return out


def blocks(units: dict[int, str], kwh: dict[int, float], buy: list[float], at: Callable[[int], datetime]) -> list[dict[str, Any]]:
    """The hours as blocks for the cards: [{kind, start, stop, kwh, price}]."""
    hours = hours_of(units)
    out: list[dict[str, Any]] = []
    first = last = None
    for h in sorted(hours) + [None]:
        if first is not None and (h is None or h != last + 1 or hours[h] != hours[first]):
            a, b, kind = first * 4, last * 4 + 4, hours[first]
            prices = [buy[u] for u in range(a, min(b, len(buy)))]
            out.append({"kind": kind, "start": at(a).isoformat(), "stop": at(b).isoformat(),
                        "kwh": round(sum(v for u, v in kwh.items() if a <= u < b and units.get(u) == kind), 1),
                        "price": round(sum(prices) / len(prices), 4) if prices else None})
            first = None
        if h is not None:
            first = h if first is None else first
            last = h
    return out


def day_text(units: dict[int, str], at: Callable[[int], datetime], day: date) -> str:
    """A day in 24 characters, one per hour: c(harge), g(rid) or -."""
    text = ["-"] * 24
    for h, kind in hours_of(units).items():
        when = at(h * 4)
        if when.date() == day:
            text[when.hour] = SIGN[kind]
    return "".join(text)


class Log:
    """Per day what the draft said - `d2` two days before, `d1` the day before
    (each the last one) - and `real`: the last plan before the day began."""

    def __init__(self) -> None:
        self.days: dict[str, dict[str, str]] = {}

    def restore(self, data: Any) -> None:
        days = data.get("days") if isinstance(data, dict) else None
        self.days = {k: v for k, v in days.items() if isinstance(v, dict)} if isinstance(days, dict) else {}

    def as_store(self) -> dict[str, Any]:
        return {"days": self.days}

    def note(self, today: date, draft: Optional[dict[int, str]], draft_days: Iterable[date], real: dict[int, str],
             real_days: Iterable[date], at: Callable[[int], datetime]) -> bool:
        """True when something changed. Days before today stay as they are."""
        changed = False
        for plan, days, real_one in ((draft, draft_days, False), (real, real_days, True)):
            for day in days if plan is not None else ():
                ahead = (day - today).days
                if ahead < 1:
                    continue
                key, text = "real" if real_one else f"d{ahead}", day_text(plan, at, day)
                row = self.days.setdefault(day.isoformat(), {})
                if row.get(key) != text:
                    row[key] = text
                    changed = True
        oldest = (today - timedelta(days=KEEP_DAYS)).isoformat()
        for day in [d for d in self.days if d < oldest]:
            del self.days[day]
            changed = True
        return changed
