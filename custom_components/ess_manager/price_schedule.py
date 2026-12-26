"""When to fetch the prices of jeroen.nl (as of 2026.12.21) - pure Python.

One answer has both the published prices and the forecast after them, with the
time the forecast was made. What's asked for depends on what can be new:

- **the forecast**: the times of day it's usually made are learned from the
  ones seen (`learned`). From such a time on every 15 minutes until the new one
  is in, at most 2 hours - then it's left out that day;
- **tomorrow's prices**: from 13:00 on every 15 minutes until they're complete;
- without any price for now to plan with: every 15 minutes;
- otherwise every 3 hours, for a forecast at another time than usual. Every
  hour while no time is learned yet, or when the last try failed.

Every installation starts a little later than the learned time and 13:00, by an
amount of its own (`offset`), so they don't all ask at the same moment.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from statistics import median
from typing import Any, Iterable, Optional

RETRY = 900               # while something new is expected
HOURLY = 3600             # nothing learned yet, or the last try failed
QUIET = 3 * 3600          # nothing new expected
PRICES_FROM = 13 * 60     # minute of the day tomorrow's prices are looked for
WAIT = 2 * 3600           # how long a forecast is waited for after its usual time
EARLY = 3600              # made this much before its usual time: it's that one
LEARN_DAYS = 7
LEARN_MIN = 2             # seen on that many days around the same time
NEAR = 30                 # minutes: the same time
MAX_TIMES = 3             # per day
DAY = 1440


def learned(made: Iterable[float], now: datetime) -> list[int]:
    """The minutes of the day (local time) a forecast is usually made, from
    the times the last ones were made."""
    seen = []
    for ts in made:
        if 0 <= now.timestamp() - ts <= LEARN_DAYS * 86400:
            at = datetime.fromtimestamp(ts, now.tzinfo)
            seen.append((at.date(), at.hour * 60 + at.minute))
    out: list[int] = []
    while seen and len(out) < MAX_TIMES:
        best: tuple[int, int, list[int]] = (0, 0, [])
        for _, middle in seen:
            # minutes from `middle`, also over midnight
            off = {(d, m): (m - middle + DAY // 2) % DAY - DAY // 2 for d, m in seen}
            near = {k: v for k, v in off.items() if abs(v) <= NEAR}
            days = len({d for d, _ in near})
            if days > best[0]:
                best = (days, middle, list(near.values()))
        days, middle, offs = best
        if days < LEARN_MIN:
            break
        out.append(int((middle + median(offs)) // 1) % DAY)
        seen = [(d, m) for d, m in seen if abs((m - middle + DAY // 2) % DAY - DAY // 2) > NEAR]
    return sorted(out)


def _at(day: date, minute: int, now: datetime) -> float:
    return datetime.combine(day, time(minute // 60, minute % 60), now.tzinfo).timestamp()


def tomorrow(now: datetime) -> range:
    """The start of every quarter of tomorrow (92 or 100 when the clock changes)."""
    day = now.date() + timedelta(days=1)
    return range(int(_at(day, 0, now)), int(_at(day + timedelta(days=1), 0, now)), 900)


def plan(now: datetime, fetched_at: float, made: Optional[float], times: list[int], *,
         has_prices: bool, has_tomorrow: bool, failed: bool, offset: int = 0) -> dict[str, Any]:
    """{waiting: what's expected now (`prices_now`, `prices`, `forecast` or
    None), next: epoch of the next fetch - now or earlier: fetch}. `made`: of
    the last forecast fetched, `fetched_at`: the last try."""
    ts, today = now.timestamp(), now.date()
    if fetched_at > ts:          # the clock was set back
        fetched_at = 0.0
    prices_from = _at(today, PRICES_FROM, now) + offset
    waiting = None
    if not has_prices:
        waiting = "prices_now"
    elif not has_tomorrow and ts >= prices_from:
        waiting = "prices"
    else:
        for day in (today - timedelta(days=1), today):
            for minute in times:
                usual = _at(day, minute, now)
                if usual + offset <= ts < usual + WAIT + offset and (made is None or made < usual - EARLY):
                    waiting = "forecast"
    if waiting:
        return {"waiting": waiting, "next": fetched_at + RETRY}
    starts = [_at(day, minute, now) + offset for day in (today, today + timedelta(days=1)) for minute in times]
    starts += [_at(today + timedelta(days=1), PRICES_FROM, now) + offset] + ([] if has_tomorrow else [prices_from])
    after = fetched_at + (HOURLY if failed or not times else QUIET)
    # (a start before the last try's 15 minutes are over waits for those)
    return {"waiting": None, "next": min([after] + [max(s, fetched_at + RETRY) for s in starts if s > ts])}
