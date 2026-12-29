"""The inverter's own efficiency, measured (as of 2026.12.24.4).

Three meters around the inverter: the AC power at its grid side (AC-in,
+ = from the grid), at its house side (AC-out, + = to the house) and the
battery's (DC, + = it charges). What goes in at AC-in and doesn't come out at
AC-out went to the battery, or came from it:

    charging      battery / (AC-in - AC-out)
    discharging   (AC-out - AC-in) / battery

The household is measured, so appliances switching don't matter. With several
inverters (three phases) every side is the sum of its sensors.

Worked out per night, from noon to noon, with the recorder's 5-minute means:
only while it's dark - a solar charger (MPPT) charges the battery past the
inverter - and only 5 minutes whose neighbours are about the same, so nothing
of a start or stop is in it. For the diagnostics and the chart in the settings
screen: nothing plans with it.

The battery's own round trip comes from the Energy dashboard's battery meters
over the last months (battery_round_trip); together they compare with the
efficiency settings.

Pure: powers in kW, times epoch seconds.
"""
from __future__ import annotations

from itertools import combinations
from typing import Any, Callable, Optional

SLOT_S = 300
MIN_KW = 0.2            # less at the battery: mostly the inverter's own usage and the meters' error
STEADY_SHARE = 0.2      # the 5 minutes before and after within this share ...
STEADY_KW = 0.1         # ... or this much
PLAUSIBLE = (0.3, 1.1)  # outside it a sensor is missing, or has its direction reversed
BANDS_KW = (0.5, 1.0, 2.0, 4.0, 7.0, 10.0)      # the battery's power, upper limits
HIGH_KW = 1.0           # charges and sales: what the efficiency settings are about
KEEP_NIGHTS = 45
MIN_SLOTS = 3           # a night with fewer isn't in the spread, nor a power in the chart

BATTERY_DAYS = 90
BATTERY_MIN_DAYS = 14
BATTERY_MIN_CYCLES = 5  # times its capacity charged
BATTERY_PLAUSIBLE = (0.7, 1.0)
METERS_SHARE = 0.03     # the battery meters and the shunt agree within this share of what was charged

Series = dict[int, float]


def total(series: list[Series]) -> Series:
    """The sum of the sensors, only where they all have a value."""
    if not series:
        return {}
    first, *rest = series
    return {t: v + sum(s[t] for s in rest) for t, v in first.items() if all(t in s for s in rest)}


def band(kw: float) -> int:
    return next((i for i, limit in enumerate(BANDS_KW) if kw < limit), len(BANDS_KW))


def night(ac_in: Series, ac_out: Optional[Series], battery: Series, dark: Callable[[int], bool]) -> dict[str, Any]:
    """One night: {"charge"/"discharge": {band: [slots, AC kWh, DC kWh]},
    "odd": slots with an impossible outcome}. `ac_out` None: nothing is
    connected there."""
    out: dict[str, Any] = {"charge": {}, "discharge": {}, "odd": 0}
    for t, dc in battery.items():
        if abs(dc) < MIN_KW or t not in ac_in or (ac_out is not None and t not in ac_out):
            continue
        beside = [battery.get(t - SLOT_S), battery.get(t + SLOT_S)]
        if any(v is None or abs(v - dc) > max(STEADY_SHARE * abs(dc), STEADY_KW) for v in beside):
            continue
        if not dark(t):
            continue
        ac = ac_in[t] - (ac_out[t] if ac_out is not None else 0.0)
        part = dc / ac if dc > 0 and ac > 0 else ac / dc if dc < 0 and ac < 0 else 0.0
        if not PLAUSIBLE[0] <= part <= PLAUSIBLE[1]:
            out["odd"] += 1
            continue
        row = out["charge" if dc > 0 else "discharge"].setdefault(str(band(abs(dc))), [0, 0.0, 0.0])
        row[0] += 1
        row[1] = round(row[1] + abs(ac) * SLOT_S / 3600, 4)
        row[2] = round(row[2] + abs(dc) * SLOT_S / 3600, 4)
    return out


def fit_loss(points: list[tuple[float, float, float]]) -> Optional[list[float]]:
    """The inverter's loss as a + b P + c P^2 (kW): its own usage, what grows
    with the power, and the heat at high power - none below zero. `points`:
    (battery kW, loss kW, weight); the efficiency's error counts, so
    relative to the power. None with fewer than three powers."""
    if len(points) < 3:
        return None
    rows = [((1.0 / p, 1.0, p), loss / p, w) for p, loss, w in points]
    best: Optional[tuple[float, list[float]]] = None
    for n in (3, 2, 1):
        for used in combinations(range(3), n):
            solved = _solve([[sum(w * x[i] * x[j] for x, _, w in rows) for j in used] for i in used],
                            [sum(w * x[i] * y for x, y, w in rows) for i in used])
            if solved is None or min(solved) < 0:
                continue
            full = [0.0, 0.0, 0.0]
            for i, v in zip(used, solved):
                full[i] = v
            error = sum(w * (sum(f * v for f, v in zip(full, x)) - y) ** 2 for x, y, w in rows)
            if best is None or error < best[0] - 1e-12:
                best = (error, full)
    return [round(v, 6) for v in best[1]] if best else None


def _solve(a: list[list[float]], b: list[float]) -> Optional[list[float]]:
    m = [[*row, v] for row, v in zip(a, b)]
    size = len(m)
    for i in range(size):
        pivot = max(range(i, size), key=lambda r: abs(m[r][i]))
        if abs(m[pivot][i]) < 1e-12:
            return None
        m[i], m[pivot] = m[pivot], m[i]
        for r in range(size):
            if r != i:
                f = m[r][i] / m[i][i]
                m[r] = [x - f * y for x, y in zip(m[r], m[i])]
    return [m[i][size] / m[i][i] for i in range(size)]


def battery_round_trip(charged: dict[int, float], discharged: dict[int, float], shunt_kw: dict[int, float],
                       soc0: Optional[float], soc1: Optional[float], capacity_kwh: float) -> dict[str, Any]:
    """The battery's own efficiency, there and back, from its meters per day
    (kWh, keyed by the day's start), corrected for what's in it at the start
    and the end. {"percent": ...} or {"reason": ...}.

    With meters at the AC side the inverter's loss is in it as well: what
    they say remained in the battery is then more than the shunt's
    (`shunt_kw`, the day's mean, + = it charges)."""
    days = sorted(set(charged) & set(discharged))
    total_in, total_out = sum(charged[d] for d in days), sum(discharged[d] for d in days)
    out: dict[str, Any] = {"days": len(days), "charged_kwh": round(total_in, 1), "discharged_kwh": round(total_out, 1)}
    if len(days) < BATTERY_MIN_DAYS or total_in < BATTERY_MIN_CYCLES * capacity_kwh or total_out <= 0:
        return {**out, "reason": "too_little"}
    both = [d for d in days if d in shunt_kw]
    if len(both) < BATTERY_MIN_DAYS:
        return {**out, "reason": "no_shunt"}
    part = sum(charged[d] for d in both)
    apart = (part - sum(discharged[d] for d in both) - sum(shunt_kw[d] * 24 for d in both)) / part if part else 1.0
    out["meters_apart_percent"] = round(100 * apart, 1)
    if abs(apart) > METERS_SHARE:
        return {**out, "reason": "ac_side" if apart > 0 else "meters_differ"}
    if soc0 is None or soc1 is None:
        return {**out, "reason": "no_soc"}
    # in x e - out / e = what it holds more at the end
    more = (soc1 - soc0) / 100.0 * capacity_kwh
    half = (more + (more * more + 4 * total_in * total_out) ** 0.5) / (2 * total_in)
    if not BATTERY_PLAUSIBLE[0] <= half * half <= BATTERY_PLAUSIBLE[1] + 0.005:
        return {**out, "reason": "implausible", "found_percent": round(100 * half * half, 1)}
    return {**out, "percent": round(min(100 * half * half, 100.0), 1)}


def _percent(side: str, ac: float, dc: float) -> Optional[float]:
    num, den = (dc, ac) if side == "charge" else (ac, dc)
    return round(100.0 * num / den, 1) if den > 0 else None


class InverterEfficiency:
    def __init__(self) -> None:
        self.nights: dict[str, dict[str, Any]] = {}     # the noon it began (epoch) -> night()
        self.until = 0                                  # worked out up to this noon
        self.sources: Any = None                        # other sensors: start again
        self.missing: list[str] = []                    # no 5-minute statistics
        self.error: Optional[str] = None
        self.battery: Optional[dict[str, Any]] = None   # battery_round_trip()
        self.battery_until = 0
        self._card: Optional[dict[str, Any]] = None

    def as_store(self) -> dict[str, Any]:
        return {"nights": self.nights, "until": self.until, "sources": self.sources,
                "battery": self.battery, "battery_until": self.battery_until}

    def restore(self, data: Any) -> None:
        if isinstance(data, dict) and isinstance(data.get("nights"), dict):
            self.nights, self.until, self.sources = data["nights"], int(data.get("until") or 0), data.get("sources")
            self.battery, self.battery_until = data.get("battery"), int(data.get("battery_until") or 0)
            self._card = None

    def use(self, sources: Optional[list[Any]]) -> None:
        if sources != self.sources:
            self.nights, self.until, self.sources, self.missing, self.error = {}, 0, sources, [], None
            self.battery, self.battery_until, self._card = None, 0, None

    def take_battery(self, until: int, result: Optional[dict[str, Any]]) -> None:
        self.battery, self.battery_until, self._card = result, until, None

    def add(self, noon: int, until: int, result: Optional[dict[str, Any]]) -> None:
        self.until, self._card = until, None
        if result and (result["charge"] or result["discharge"] or result["odd"]):
            self.nights[str(noon)] = result
        for key in sorted(self.nights, key=int)[:-KEEP_NIGHTS]:
            del self.nights[key]

    def _side(self, side: str) -> Optional[dict[str, Any]]:
        bands: dict[int, list[float]] = {}
        per_night: list[float] = []
        high = [0, 0.0, 0.0]
        for result in self.nights.values():
            mine = [0, 0.0, 0.0]
            for key, row in result[side].items():
                to = [bands.setdefault(int(key), [0, 0.0, 0.0])]
                if int(key) >= band(HIGH_KW):
                    to += [high, mine]
                for target in to:
                    for i in range(3):
                        target[i] += row[i]
            if mine[0] >= MIN_SLOTS:
                per_night.append(_percent(side, mine[1], mine[2]))
        if not bands:
            return None
        per_night.sort()
        return {
            # from HIGH_KW up, weighed by energy
            "percent": _percent(side, high[1], high[2]), "from_kw": HIGH_KW, "nights": len(per_night),
            "minutes": high[0] * SLOT_S // 60, "lowest_night": per_night[0] if per_night else None,
            "middle_night": per_night[len(per_night) // 2] if per_night else None,
            "highest_night": per_night[-1] if per_night else None,
            "by_power": [{
                "kw": f"{(0.0, *BANDS_KW)[i] or MIN_KW:g}-{BANDS_KW[i]:g}" if i < len(BANDS_KW) else f"{BANDS_KW[-1]:g}+",
                "percent": _percent(side, row[1], row[2]), "minutes": row[0] * SLOT_S // 60,
                "mean_kw": round(row[2] * 3600 / (row[0] * SLOT_S), 2), "ac_kwh": round(row[1], 2), "dc_kwh": round(row[2], 2),
            } for i, row in sorted(bands.items())],
        }

    def card(self) -> Optional[dict[str, Any]]:
        """For the chart in the settings screen: per side the measured points
        [battery kW, %] and the loss line through them, and what the inverter
        and the battery make together. None without the sensors."""
        if self.sources is None:
            return None
        if self._card is None:
            out: dict[str, Any] = {"nights": len(self.nights), "battery": self.battery,
                                   "missing": self.missing, "odd": False}
            minutes = 0
            for side in ("charge", "discharge"):
                found = self._side(side)
                rows = [b for b in found["by_power"] if b["minutes"] * 60 >= MIN_SLOTS * SLOT_S] if found else []
                minutes += sum(b["minutes"] for b in rows)
                points = [(b["mean_kw"], abs(b["ac_kwh"] - b["dc_kwh"]) * 60 / b["minutes"]
                           if (b["ac_kwh"] >= b["dc_kwh"]) == (side == "charge") else 0.0, float(b["minutes"])) for b in rows]
                half = (self.battery or {}).get("percent")
                percent = found["percent"] if found else None
                out[side] = {
                    "percent": percent, "points": [[b["mean_kw"], b["percent"]] for b in rows], "loss": fit_loss(points),
                    "together": round(percent * (half / 100) ** 0.5, 1) if percent is not None and half else None,
                }
            odd = sum(n["odd"] for n in self.nights.values()) * SLOT_S // 60
            out["odd"] = odd > 60 and odd > minutes      # mostly impossible outcomes: a sensor is reversed or missing
            self._card = out
        return self._card

    def as_dict(self) -> Optional[dict[str, Any]]:
        if self.sources is None:
            return None
        return {
            "charge": self._side("charge"), "discharge": self._side("discharge"),
            "nights": len(self.nights), "until": self.until or None,
            "odd_minutes": sum(n["odd"] for n in self.nights.values()) * SLOT_S // 60,
            "no_statistics": self.missing, "error": self.error, "battery": self.battery,
            "loss": {side: self.card()[side]["loss"] for side in ("charge", "discharge")},
        }
