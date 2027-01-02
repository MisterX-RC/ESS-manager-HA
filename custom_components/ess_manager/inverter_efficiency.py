"""The inverter's own efficiency, measured (as of 2026.12.24.4).

Three meters around the inverter: the AC power at its grid side (AC-in,
+ = from the grid), at its house side (AC-out, + = to the house) and the
battery's (DC, + = it charges). What goes in at AC-in and doesn't come out at
AC-out went to the battery, or came from it:

    charging      battery / (AC-in - AC-out)
    discharging   (AC-out - AC-in) / battery

The household is measured, so appliances switching don't matter. With several
inverters (three phases) every side is the sum of its sensors.

Worked out per day, from noon to noon, with the recorder's 5-minute means: only
5 minutes whose neighbours are about the same, so nothing of a start or stop is
in it. Solar panels on an AC inverter go through the same sum, at either side,
so daylight counts as well (as of 2026.12.24.5). Not with DC solar: a solar
charger (MPPT) charges the battery past the inverter. Dark and daylight are kept
apart, so that setting can change, and daylight that contradicts the dark is
left out (_daylight). For the diagnostics and the chart in the settings
screen, and as of 2026.12.40 for the speed per charge (pace.py) when that's
switched on.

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
DAY_APART = 0.04        # daylight and dark agree within this share of the power
DAY_SLOTS = 12          # ... judged from this many 5 minutes
PLAUSIBLE = (0.3, 1.1)  # outside it a sensor is missing, or has its direction reversed
# the battery's power, upper limits: per kW, wider for the big ones (as of 2026.12.42)
BANDS_KW = (0.5, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0, 13.0, 16.0, 20.0)
HIGH_KW = 1.0           # charges and sales: what the efficiency settings are about
ODD_SLOTS = 12          # an impossible outcome this many 5 minutes in a night ...
ODD_SHARE = 0.25        # ... and this share of them: worth a notice
KEEP_NIGHTS = 45        # of a power that isn't in these, the last measurement stays
MIN_SLOTS = 3           # a day with fewer isn't in the spread, nor a power in the chart

BATTERY_DAYS = 90
BATTERY_MIN_DAYS = 14
BATTERY_MIN_CYCLES = 5  # times its capacity charged
BATTERY_PLAUSIBLE = (0.7, 1.0)
LEVEL_S = 3 * 3600      # the battery level within this long of the start and the end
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
    """One day, from noon to noon, while it's dark: {"charge"/"discharge":
    {band: [slots, AC kWh, DC kWh]}, "odd": slots with an impossible
    outcome, "high_odd": those from HIGH_KW up}; "day": the same for its daylight. `ac_out` None: nothing is
    connected there."""
    day: dict[str, Any] = {"charge": {}, "discharge": {}, "odd": 0}
    night_: dict[str, Any] = {"charge": {}, "discharge": {}, "odd": 0, "high_odd": 0, "day": day}
    for t, dc in battery.items():
        if abs(dc) < MIN_KW or t not in ac_in or (ac_out is not None and t not in ac_out):
            continue
        beside = [battery.get(t - SLOT_S), battery.get(t + SLOT_S)]
        if any(v is None or abs(v - dc) > max(STEADY_SHARE * abs(dc), STEADY_KW) for v in beside):
            continue
        out = night_ if dark(t) else day
        ac = ac_in[t] - (ac_out[t] if ac_out is not None else 0.0)
        part = dc / ac if dc > 0 and ac > 0 else ac / dc if dc < 0 and ac < 0 else 0.0
        if not PLAUSIBLE[0] <= part <= PLAUSIBLE[1]:
            out["odd"] += 1
            if out is night_ and abs(dc) >= HIGH_KW:
                night_["high_odd"] += 1
            continue
        row = out["charge" if dc > 0 else "discharge"].setdefault(str(band(abs(dc))), [0, 0.0, 0.0])
        row[0] += 1
        row[1] = round(row[1] + abs(ac) * SLOT_S / 3600, 4)
        row[2] = round(row[2] + abs(dc) * SLOT_S / 3600, 4)
    return night_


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


def known_levels(days: dict[int, int], soc: dict[int, float]) -> Optional[tuple[int, int, float, float]]:
    """The first and the last day to count, and the battery level (%) at the
    start and the end of them: the meters often began somewhere during their
    first day, with no level at its midnight (as of 2026.12.24.6). `days`:
    each day's start -> its end; `soc`: the hours' means."""
    def level(a: int, b: int, pick: Callable[..., int]) -> Optional[float]:
        hours = [t for t in soc if a <= t < b]
        return soc[pick(hours)] if hours else None

    begin = next(((d, v) for d in sorted(days) if (v := level(d, d + LEVEL_S, min)) is not None), None)
    finish = next(((d, v) for d in sorted(days, reverse=True) if (v := level(days[d] - LEVEL_S, days[d], max)) is not None), None)
    if begin is None or finish is None or finish[0] < begin[0]:
        return None
    return begin[0], finish[0], begin[1], finish[1]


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
    out: dict[str, Any] = {"days": len(days), "charged_kwh": round(total_in, 1), "discharged_kwh": round(total_out, 1),
                           "soc_start": soc0, "soc_end": soc1}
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
        self.dc_solar = False                           # a solar charger on the battery: only the dark
        self._card: Optional[dict[str, Any]] = None

    def as_store(self) -> dict[str, Any]:
        return {"nights": self.nights, "until": self.until, "sources": self.sources,
                "battery": self.battery, "battery_until": self.battery_until}

    def restore(self, data: Any) -> None:
        if isinstance(data, dict) and isinstance(data.get("nights"), dict):
            self.nights, self.until, self.sources = data["nights"], int(data.get("until") or 0), data.get("sources")
            self.battery, self.battery_until = data.get("battery"), int(data.get("battery_until") or 0)
            if (self.battery or {}).get("reason") == "no_soc":      # looked for in the wrong hours up to 2026.12.24.5
                self.battery_until = 0
            self._card = None

    def use(self, sources: Optional[list[Any]], dc_solar: bool = False) -> None:
        if dc_solar != self.dc_solar:
            self.dc_solar, self._card = dc_solar, None
        if sources != self.sources:
            self.nights, self.until, self.sources, self.missing, self.error = {}, 0, sources, [], None
            self.battery, self.battery_until, self._card = None, 0, None

    def take_battery(self, until: int, result: Optional[dict[str, Any]]) -> None:
        self.battery, self.battery_until, self._card = result, until, None

    def add(self, noon: int, until: int, result: Optional[dict[str, Any]]) -> None:
        self.until, self._card = until, None
        if result and any(part["charge"] or part["discharge"] or part["odd"] for part in self._parts(result, True, True)):
            self.nights[str(noon)] = result
        self._forget()

    def _forget(self) -> None:
        """Only the last nights count, but an inverter's efficiency doesn't
        expire: a power stays measured until there's a newer measurement of
        it (as of 2027.1.0-b3; until then it was learned again)."""
        order = sorted(self.nights, key=int, reverse=True)
        slots: dict[tuple[str, str, str], int] = {}

        def parts(result: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
            return [("dark", result), *([("day", result["day"])] if result.get("day") else [])]

        for i, key in enumerate(order):
            result = self.nights[key]
            if i >= KEEP_NIGHTS:
                old, left = result, False
                result = {"charge": {}, "discharge": {}, "odd": 0, "day": {"charge": {}, "discharge": {}, "odd": 0}}
                for name, part in parts(old):
                    to = result["day"] if name == "day" else result
                    for side in ("charge", "discharge"):
                        to[side] = {b: row for b, row in part[side].items() if slots.get((name, side, b), 0) < MIN_SLOTS}
                        left = left or bool(to[side])
                if not left:
                    del self.nights[key]
                    continue
                self.nights[key] = result
            for name, part in parts(result):
                for side in ("charge", "discharge"):
                    for b, row in part[side].items():
                        slots[name, side, b] = slots.get((name, side, b), 0) + row[0]

    @staticmethod
    def _parts(result: dict[str, Any], dark: bool, daylight: bool) -> list[dict[str, Any]]:
        return [*([result] if dark else []), *([result["day"]] if daylight and result.get("day") else [])]

    def _sums(self, side: str, dark: bool, daylight: bool) -> dict[int, list[float]]:
        out: dict[int, list[float]] = {}
        for result in self.nights.values():
            for part in self._parts(result, dark, daylight):
                for key, row in part[side].items():
                    to = out.setdefault(int(key), [0, 0.0, 0.0])
                    for i in range(3):
                        to[i] += row[i]
        return out

    def _odd(self, dark: bool, daylight: bool) -> int:
        return sum(p["odd"] for r in self.nights.values() for p in self._parts(r, dark, daylight)) * SLOT_S // 60

    def mismatch(self) -> bool:
        """The last night with enough to judge: an hour or more, and a good
        part of it, in which the meters can't belong to each other (as of
        2027.1.0). Only charges and sales: at less the inverter's own usage
        makes the outcome odd. With two of three inverters missing a charge
        is impossible, a discharge just looks bad, so a part is enough."""
        for key in sorted(self.nights, key=int, reverse=True):
            result = self.nights[key]
            if "high_odd" not in result:        # from before this was kept
                return False
            odd = result["high_odd"]
            slots = odd + sum(row[0] for side in ("charge", "discharge") for b, row in result[side].items() if int(b) >= band(HIGH_KW))
            if slots >= ODD_SLOTS:
                return odd >= ODD_SLOTS and odd >= ODD_SHARE * slots
        return False

    def _daylight(self) -> str:
        """"used"; "dc_solar" (set in Configure); or "differs": by day the
        outcome is impossible or isn't what it is in the dark. Then a solar
        charger was overlooked, or AC-out never goes below zero."""
        if self.dc_solar:
            return "dc_solar"
        slots, odd = 0, self._odd(False, True) * 60 // SLOT_S
        apart = weight = 0.0
        for side in ("charge", "discharge"):
            day, dark = self._sums(side, False, True), self._sums(side, True, False)
            slots += sum(row[0] for row in day.values())
            high = [sum(row[i] for key, row in day.items() if key >= band(HIGH_KW)) for i in range(3)]
            if high[0] >= DAY_SLOTS and (_percent(side, high[1], high[2]) or 0.0) > 100.5:
                return "differs"
            for key in day.keys() & dark.keys():
                if key < band(HIGH_KW):
                    continue
                # the loss at the day's power, as the dark has it: a band is wide
                (p, loss), (p0, loss0) = (
                    (dc * 3600 / (n * SLOT_S), abs(ac - dc) * 3600 / (n * SLOT_S) * (1 if (ac >= dc) == (side == "charge") else -1))
                    for n, ac, dc in (day[key], dark[key]))
                w = min(day[key][0], dark[key][0])
                apart += w * (loss - loss0 - 0.04 * (p - p0)) / p
                weight += w
        if (odd >= DAY_SLOTS and odd > slots) or (weight >= DAY_SLOTS and abs(apart) / weight > DAY_APART):
            return "differs"
        return "used"

    def _side(self, side: str) -> Optional[dict[str, Any]]:
        daylight = self._daylight() == "used"
        bands: dict[int, list[float]] = {}
        per_day: list[float] = []
        high = [0, 0.0, 0.0]
        for result in self.nights.values():
            mine = [0, 0.0, 0.0]
            for key, row in [i for part in self._parts(result, True, daylight) for i in part[side].items()]:
                to = [bands.setdefault(int(key), [0, 0.0, 0.0])]
                if int(key) >= band(HIGH_KW):
                    to += [high, mine]
                for target in to:
                    for i in range(3):
                        target[i] += row[i]
            if mine[0] >= MIN_SLOTS:
                per_day.append(_percent(side, mine[1], mine[2]))
        if not bands:
            return None
        per_day.sort()
        return {
            # from HIGH_KW up, weighed by energy
            "percent": _percent(side, high[1], high[2]), "from_kw": HIGH_KW, "days": len(per_day),
            "minutes": high[0] * SLOT_S // 60, "lowest_day": per_day[0] if per_day else None,
            "middle_day": per_day[len(per_day) // 2] if per_day else None,
            "highest_day": per_day[-1] if per_day else None,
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
            daylight = self._daylight()
            days = sum(any(part["charge"] or part["discharge"] for part in self._parts(r, True, daylight == "used"))
                       for r in self.nights.values())
            out: dict[str, Any] = {"days": days, "daylight": daylight, "battery": self.battery,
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
                    "percent": percent, "days": found["days"] if found else 0, "points": [[b["mean_kw"], b["percent"]] for b in rows], "loss": fit_loss(points),
                    "together": round(percent * (half / 100) ** 0.5, 1) if percent is not None and half else None,
                }
            odd = self._odd(True, daylight == "used")
            out["odd"] = odd > 60 and odd > minutes      # mostly impossible outcomes: a sensor is reversed or missing
            self._card = out
        return self._card

    def as_dict(self) -> Optional[dict[str, Any]]:
        if self.sources is None:
            return None
        return {
            "charge": self._side("charge"), "discharge": self._side("discharge"),
            "days": self.card()["days"], "until": self.until or None,
            "odd_minutes": self._odd(True, False),
            "daylight": {
                "state": self._daylight(), "odd_minutes": self._odd(False, True),
                **{f"{side}_{name}": [[band_, row[0] * SLOT_S // 60, _percent(side, row[1], row[2])]
                                      for band_, row in sorted(self._sums(side, name == "dark", name == "day").items())]
                   for side in ("charge", "discharge") for name in ("day", "dark")},
            },
            "no_statistics": self.missing, "error": self.error, "battery": self.battery,
            "loss": {side: self.card()[side]["loss"] for side in ("charge", "discharge")},
        }
