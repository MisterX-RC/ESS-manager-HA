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
of a start or stop is in it. Only for the diagnostics: nothing plans with it.

Pure: powers in kW, times epoch seconds.
"""
from __future__ import annotations

from typing import Any, Callable, Optional

SLOT_S = 300
MIN_KW = 0.2            # less at the battery: mostly the inverter's own usage and the meters' error
STEADY_SHARE = 0.2      # the 5 minutes before and after within this share ...
STEADY_KW = 0.1         # ... or this much
PLAUSIBLE = (0.3, 1.1)  # outside it a sensor is missing, or has its direction reversed
BANDS_KW = (0.5, 1.0, 2.0, 4.0, 7.0, 10.0)      # the battery's power, upper limits
HIGH_KW = 1.0           # charges and sales: what the efficiency settings are about
KEEP_NIGHTS = 45
MIN_SLOTS = 3           # a night with fewer isn't in the spread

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

    def as_store(self) -> dict[str, Any]:
        return {"nights": self.nights, "until": self.until, "sources": self.sources}

    def restore(self, data: Any) -> None:
        if isinstance(data, dict) and isinstance(data.get("nights"), dict):
            self.nights, self.until, self.sources = data["nights"], int(data.get("until") or 0), data.get("sources")

    def use(self, sources: Optional[list[Any]]) -> None:
        if sources != self.sources:
            self.nights, self.until, self.sources, self.missing, self.error = {}, 0, sources, [], None

    def add(self, noon: int, until: int, result: Optional[dict[str, Any]]) -> None:
        self.until = until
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
                "ac_kwh": round(row[1], 2), "dc_kwh": round(row[2], 2),
            } for i, row in sorted(bands.items())],
        }

    def as_dict(self) -> Optional[dict[str, Any]]:
        if self.sources is None:
            return None
        return {
            "charge": self._side("charge"), "discharge": self._side("discharge"),
            "nights": len(self.nights), "until": self.until or None,
            "odd_minutes": sum(n["odd"] for n in self.nights.values()) * SLOT_S // 60,
            "no_statistics": self.missing, "error": self.error,
        }
