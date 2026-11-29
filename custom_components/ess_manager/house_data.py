"""The house's own hourly data for the diagnostics (as of 2026.11.67).

What the heat pump's house model learns from - indoor and outdoor
temperature, the heat pump's electricity and heat, sun, wind, COP, the
household's own heat, the thermostat's wanted temperature and demand, the
hours floor control switched and the minimum floor temperature's heat -
packed as equal-length columns per hour, so the house can be studied (and
other ways of heating it played) from a diagnostics download alone. Pure
Python: the reading from the recorder is done by the caller.
"""
from __future__ import annotations

from typing import Any, Mapping, Optional

HOUR = 3600
DIGITS = 3


def _round(value: Any, digits: int) -> Optional[float]:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if v != v:  # NaN
        return None
    return round(v, digits)


def pack(series: Mapping[str, Optional[Mapping[int, Any]]], start: int, end: int, step: int = HOUR,
         digits: int = DIGITS) -> dict[str, Any]:
    """The series as columns from `start` to `end` (epoch, end not included)
    in slots of `step` seconds: {"start", "step", "n", "series": {name:
    [value or None per slot]}, "missing": [names without any value]}. Keys
    of a series are the slot's start (epoch, int or str); values outside
    the range are left out, an empty slot is None."""
    start = int(start) // step * step
    end = int(end)
    n = max((end - start + step - 1) // step, 0)
    cols: dict[str, list[Optional[float]]] = {}
    missing: list[str] = []
    for name, values in series.items():
        col: list[Optional[float]] = [None] * n
        found = False
        for k, v in (values or {}).items():
            try:
                ts = int(k)
            except (TypeError, ValueError):
                continue
            i = (ts - start) // step
            if 0 <= i < n and ts >= start:
                r = _round(v, digits)
                if r is not None:
                    col[i] = r
                    found = True
        if found:
            cols[name] = col
        else:
            missing.append(name)
    return {"start": start, "step": step, "n": n, "series": cols, "missing": missing}


def floor_rows(records: Optional[list[Mapping[str, Any]]], keys: tuple[str, ...]) -> dict[str, Any]:
    """Floor control's hour records, all of them (also the hours the heat
    pump didn't run), as rows of `keys`."""
    return {"keys": list(keys), "rows": [[r.get(k) for k in keys] for r in (records or [])]}
