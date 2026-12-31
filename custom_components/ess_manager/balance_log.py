"""How long balancing the cells takes (as of 2026.12.45).

A session begins when the battery's voltage reaches the full-charge target
and lasts until the cells are balanced: what plans.compute_full_charge_plan
calls confirmed. Meanwhile the difference between the cells is kept every
quarter of an hour. Only for the diagnostics; nothing is decided on it.

Pure: times epoch seconds.
"""
from __future__ import annotations

from typing import Any, Optional

SAMPLE_S = 900
KEEP = 60               # sessions
MAX_SAMPLES = 130       # over a day
VOLTAGE_MARGIN = 0.1    # as plans.py: at the target
FULL_SOC = 99.5
AGAIN_SOC = 97.0        # after one that ended: only below this a next full battery is another one
LAPSE_S = 7200          # the voltage dropped this long ago (clouds, a kettle: it goes on)

BALANCED, TIMEOUT, STOPPED = "balanced", "timeout", "stopped"


class BalanceLog:
    def __init__(self) -> None:
        self.sessions: list[dict[str, Any]] = []
        self.open: Optional[dict[str, Any]] = None
        self._at = 0.0              # when the voltage was last at the target
        self._wait = False          # it ended, the battery is still full
        self._holding = False

    def as_store(self) -> dict[str, Any]:
        return {"sessions": self.sessions, "open": self.open, "at": self._at, "wait": self._wait, "holding": self._holding}

    def restore(self, data: Any) -> None:
        if not isinstance(data, dict) or not isinstance(data.get("sessions"), list):
            return
        self.sessions = [s for s in data["sessions"] if isinstance(s, dict)][-KEEP:]
        self.open = data["open"] if isinstance(data.get("open"), dict) else None
        self._at, self._wait, self._holding = float(data.get("at") or 0), bool(data.get("wait")), bool(data.get("holding"))

    def as_dict(self) -> dict[str, Any]:
        return {"sessions": self.sessions, "open": self.open}

    def step(self, now: float, soc: float, volts: Optional[float], diff_mv: Optional[float], target: float,
             threshold_mv: float, holding: bool, timed_out: bool) -> None:
        """Every cycle. `holding`: the plan (or a charge that ended full) keeps the battery full for it;
        `timed_out`: the plan just gave up waiting."""
        began, self._holding = holding and not self._holding, holding
        reached = volts is not None and volts >= target - VOLTAGE_MARGIN
        if soc < AGAIN_SOC or began:
            self._wait = False
        if self.open is None and not self._wait and (holding or reached and diff_mv is not None):
            self.open = {"start": round(now), "target": None, "end": None, "result": None, "planned": holding,
                         "volts": target, "below_mv": threshold_mv, "samples": []}
            self._at = now
        if self.open is None:
            return
        self.open["planned"] = self.open["planned"] or holding
        if reached:
            self._at = now
            if self.open["target"] is None:
                self.open["target"] = round(now)
        if self.open["target"] is not None and (reached or holding):
            self._sample(now, diff_mv, volts, soc)
        if reached and soc >= FULL_SOC and diff_mv is not None and diff_mv < threshold_mv:
            self._sample(now, diff_mv, volts, soc, last=True)
            self._end(now, BALANCED)
        elif timed_out:
            self._sample(now, diff_mv, volts, soc, last=True)
            self._end(now, TIMEOUT)
        elif not holding and now - self._at > LAPSE_S:
            self._end(self._at, STOPPED)

    def _sample(self, now: float, diff_mv: Optional[float], volts: Optional[float], soc: float, last: bool = False) -> None:
        rows, since = self.open["samples"], self.open["target"]
        if since is None:
            return
        row = [round(now), None if diff_mv is None else round(diff_mv, 1), None if volts is None else round(volts, 2), round(soc, 1)]
        if rows and rows[-1][0] == row[0]:
            return
        if last or not rows or (now - since) // SAMPLE_S > (rows[-1][0] - since) // SAMPLE_S:
            if len(rows) < MAX_SAMPLES or last:
                rows.append(row)

    def _end(self, now: float, result: str) -> None:
        done, self.open = self.open, None
        if result == STOPPED and done["target"] is None:        # never got there, and nobody waited for it
            return
        self._wait = result != STOPPED          # stopped: the next time the voltage is there it's tried again
        self.sessions = [*self.sessions, {**done, "end": round(now), "result": result}][-KEEP:]
