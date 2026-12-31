"""Does the inverter do what the plan asks (as of 2026.12.24.1)?

Direct control sends a grid setpoint; this checks afterwards whether it was
taken over and whether the power really followed. It also remembers when the
plan itself changed, so a charge to 40 % instead of the 80 % announced in the
morning can be told apart from an inverter that didn't cooperate. The status
card shows it as a green check mark or an orange triangle, with the details
behind it.

Pure: the coordinator passes one observation per cycle, times are epoch
seconds, powers W (+ = from the grid / the battery charges).

Rather silent than wrong - only a deviation that's large and lasts CONFIRM_S
counts, and never:
- near full (NEAR_FULL_SOC) for a charge, near the minimum for a sale;
- when the battery already does what its own maximum speed allows;
- while the setpoint follows the battery's power (night limit);
- when the house runs from the grid and the battery rests, whatever the
  readback says (as of 2026.12.24.9).
"""
from __future__ import annotations

from collections import deque
from typing import Any, Optional

CONFIRM_S = 600             # a deviation has to last this long
CLEAR_S = 180               # and be gone this long to be over
GAP_S = 300                 # no cycle for this long: what was going on isn't known any more
KEEP_S = 86400              # events, runs and plan changes are shown for a day
KEEP_DAYS = 7               # and kept at most this long, while a shared diagnosis didn't arrive (share.py)
DAY_SAMPLES = 1440
RUN_MIN_S = 600             # a charge or sale shorter than this isn't listed
RUN_JOIN_S = 300
ENGAGED_S = 300             # it had worked this long: "stopped" instead of "didn't"

SETPOINT_MIN_W = 1000.0     # setpoint and readback: at least this far apart ...
SETPOINT_SHARE = 0.5        # ... and this share of what was sent
ASKED_MIN_W = 1000.0        # a smaller setpoint isn't judged on power
# (as of 2026.12.24.3) the power may stay this share behind what was asked (was half) ...
POWER_MARGIN = 0.15
POWER_MARGIN_MIN_W = 300.0  # ... and at least this much: a small setpoint varies more
PARTIAL_SHARE = 0.5         # it did this share of it: "less than asked" instead of "didn't"
# with only the battery's power: the house and the car take from the same
# setpoint, so only a battery that does (almost) nothing says something
BATTERY_ROOM_W = 1500.0
BATTERY_IDLE_W = 300.0
NEAR_FULL_SOC = 95.0
NEAR_EMPTY_SOC = 10.0
NEAR_MIN_SOC = 3.0          # above the minimum SOC

CHARGE = ("charge", "negative_price_charge")
SELL = ("discharge", "spike_discharge")
WATCHED = CHARGE + SELL + ("grid_use", "solar_export", "idle")

# plan changes
CHANGE_SOC = 10.0           # % the target has to differ
CHANGE_START_S = 3600
CHANGE_JOIN_S = 1800
STABLE_S = 300              # the new plan has to hold this long
SESSION_GAP_S = 3 * 3600    # blocks closer together are one charge / sale
DONE_SOC = 3.0
BUY_KINDS = ("charge", "full_charge", "spike_charge", "negative_charge")
SELL_KINDS = ("sell", "spike_sell", "negative_sell")
MAX_LIST = 12               # a day
# the settings (number entities) that change the plan
SETTINGS = ("min_soc_percent", "min_soc_surplus_percent", "max_soc_percent", "reserve_hours", "safety_buffer_percent",
            "battery_capacity_kwh", "charge_speed_kw", "discharge_speed_kw", "spike_margin", "transport_tariff",
            "planning_horizon_hours", "minimum_charge_target_kwh")


def direction(action: Optional[str]) -> int:
    return 1 if action in CHARGE else -1 if action in SELL else 0


def judge(obs: dict[str, Any]) -> Optional[str]:
    """What's wrong right now: "setpoint" (not taken over), "power" (taken
    over, but the power doesn't follow), None (fine, or nothing to say)."""
    action, asked = obs.get("action"), obs.get("asked_w")
    if action not in WATCHED or asked is None:
        return None
    sign, grid, battery = direction(action), obs.get("grid_w"), obs.get("battery_w")
    follows = None
    if sign and asked * sign >= ASKED_MIN_W:
        follows = _power_follows(obs, sign, asked * sign, grid, battery)
    readback = obs.get("readback_w")
    if readback is not None and abs(asked - readback) > max(SETPOINT_MIN_W, SETPOINT_SHARE * abs(asked)):
        # the power does what was asked: then it's the readback that's behind
        return None if follows or action == "grid_use" and _rests(grid, battery) else "setpoint"
    return "power" if follows is False else None


def _rests(grid: Optional[float], battery: Optional[float]) -> bool:
    """House from the grid: the battery does nothing, or only takes what the
    sun has left. An own automation may do that without the setpoint."""
    if battery is None:
        return False
    return abs(battery) <= BATTERY_IDLE_W or battery > 0 and grid is not None and grid <= BATTERY_IDLE_W


def _enough(power: float, asked: float) -> bool:
    return power >= asked - max(POWER_MARGIN * asked, POWER_MARGIN_MIN_W)


def _power_follows(obs: dict[str, Any], sign: int, asked: float, grid: Optional[float],
                   battery: Optional[float]) -> Optional[bool]:
    """True / False, or None when it can't or shouldn't be judged."""
    if obs.get("skip"):
        return None
    soc = obs.get("soc")
    if soc is not None:
        if sign > 0 and soc >= NEAR_FULL_SOC:
            return None
        if sign < 0 and soc <= max(NEAR_EMPTY_SOC, (obs.get("min_soc") or 0.0) + NEAR_MIN_SOC):
            return None
    most = obs.get("max_charge_w" if sign > 0 else "max_discharge_w") or asked
    # the battery does what was asked, or its own maximum: it can't do more
    if battery is not None and _enough(battery * sign, min(asked, most)):
        return True
    if grid is not None:
        return _enough(grid * sign, asked)
    if battery is None:
        return None
    # what the house (and the car) take of a charge, or add to a sale
    room = asked - (obs.get("house_w") or 0.0) if sign > 0 else asked
    if obs.get("car") and sign > 0 or room < BATTERY_ROOM_W:
        return None
    return battery * sign > BATTERY_IDLE_W


def sessions(items: list[dict[str, Any]], kinds: tuple[str, ...]) -> Optional[dict[str, float]]:
    """The first charge (or sale) of the plan: blocks close together are one.
    {start, stop, soc}; `items`: {kind, start, stop (epoch s), soc}."""
    out: Optional[dict[str, float]] = None
    for item in items:
        if item["kind"] not in kinds:
            continue
        if out is None:
            out = {"start": item["start"], "stop": item["stop"], "soc": item.get("soc")}
        elif item["start"] - out["stop"] <= SESSION_GAP_S:
            out["stop"] = max(out["stop"], item["stop"])
            if item.get("soc") is not None:
                out["soc"] = item["soc"]
        else:
            break
    return out


class Follow:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []      # the inverter didn't cooperate
        self.runs: list[dict[str, Any]] = []        # charges / sales that went as planned
        self.changes: list[dict[str, Any]] = []     # the plan changed
        self.samples: deque[list[Any]] = deque(maxlen=DAY_SAMPLES * KEEP_DAYS)     # diagnostics
        self.keep_from: Optional[float] = None      # nothing of after this goes yet; None: a day
        self._bad: Optional[dict[str, Any]] = None  # a deviation that's building up or confirmed
        self._good_since: Optional[float] = None
        self._run: Optional[dict[str, Any]] = None
        self._plan: dict[str, dict[str, Any]] = {}
        self._pending: dict[str, dict[str, Any]] = {}
        self._last: Optional[float] = None
        self.usable = False

    # -- store --
    def as_store(self) -> dict[str, Any]:
        return {"events": self.events, "runs": self.runs, "changes": self.changes, "plan": self._plan}

    def restore(self, data: Any) -> None:
        if not isinstance(data, dict):
            return
        self.events = [e for e in data.get("events") or [] if isinstance(e, dict) and "from" in e]
        for e in self.events:                       # still going on when it was stored
            e["to"] = e.get("to") or e.get("last") or e["from"]
        self.runs = [r for r in data.get("runs") or [] if isinstance(r, dict) and "from" in r]
        self.changes = [c for c in data.get("changes") or [] if isinstance(c, dict) and "at" in c]
        self._plan = data.get("plan") if isinstance(data.get("plan"), dict) else {}

    # -- one cycle --
    def step(self, now: float, obs: dict[str, Any], usable: bool) -> None:
        """`usable`: the setpoint is really sent, and there's something to
        check it with."""
        if self._last is not None and now - self._last > GAP_S:
            self._close(self._last)
            self._end_run(self._last)
            self._bad = None
        self._last, self.usable = now, usable
        self._prune(now)
        if not usable:
            self._close(now)
            self._end_run(now)
            self._bad = None
            return
        what = judge(obs)
        action, soc = obs.get("action"), obs.get("soc")
        if direction(action):
            self.samples.append([int(now), action, *(None if obs.get(k) is None else round(obs[k]) for k in
                                                     ("asked_w", "readback_w", "grid_w", "battery_w")),
                                 None if soc is None else round(soc, 1), what])
        self._follow_run(now, action, soc, what)
        bad = self._bad
        # another action is another story - except a setpoint that isn't taken over
        if bad and (what and what != bad["what"] or bad["what"] == "power" and action != bad["action"]):
            self._close(now)
            bad = self._bad = None
        if what:
            self._good_since = None
            if bad is None:
                run = self._run or {}
                bad = self._bad = {"what": what, "action": action, "from": now, "soc0": soc, "n": 0, "event": None,
                                   "stopped": (run.get("good_s") or 0) >= ENGAGED_S}
            bad["n"] += 1
            for key in ("asked_w", "readback_w", "grid_w", "battery_w"):
                value = obs.get(key)
                if value is not None:
                    total, count = bad.get(key) or (0.0, 0)
                    bad[key] = (total + value, count + 1)
            if now - bad["from"] >= CONFIRM_S:
                self._confirm(now, bad, soc)
        elif bad:
            self._good_since = self._good_since or now
            if bad["event"] is None or now - self._good_since >= CLEAR_S:
                self._close(self._good_since)
                self._bad = None

    def _confirm(self, now: float, bad: dict[str, Any], soc: Optional[float]) -> None:
        event = bad["event"]
        if event is None:
            event = bad["event"] = {"what": bad["what"], "action": bad["action"], "from": int(bad["from"]), "to": None,
                                    "stopped": bad["stopped"], "soc0": bad["soc0"], "seen": False}
            self.events.append(event)
            del self.events[:-MAX_LIST * KEEP_DAYS]
            if self._run:
                self._run["bad"] = True
        event["last"] = int(now)
        event["soc1"] = soc
        for key in ("asked_w", "readback_w", "grid_w", "battery_w"):
            if bad.get(key):
                event[key[:-2] + "_kw"] = round(bad[key][0] / bad[key][1] / 1000.0, 1)
        # it did charge or sell, only less than asked
        event["partial"] = bool(bad["what"] == "power" and event.get("grid_kw") is not None and event.get("asked_kw")
                                and event["grid_kw"] / event["asked_kw"] >= PARTIAL_SHARE)

    def _close(self, at: float) -> None:
        if self._bad and self._bad["event"] is not None and self._bad["event"]["to"] is None:
            self._bad["event"]["to"] = int(at)
        self._good_since = None

    # -- charges and sales that went as planned --
    def _follow_run(self, now: float, action: Optional[str], soc: Optional[float], what: Optional[str]) -> None:
        run = self._run
        if run and run["action"] != action:
            self._end_run(now)
            run = None
        if not direction(action):
            return
        if run is None:
            last = self.runs[-1] if self.runs else None
            if last and last["action"] == action and now - last["to"] <= RUN_JOIN_S:
                self.runs.pop()
                run = self._run = {**last, "good_s": last["to"] - last["from"], "bad": False, "at": now}
            else:
                run = self._run = {"action": action, "from": int(now), "to": int(now), "soc0": soc, "good_s": 0.0, "bad": False, "at": now}
        if what is None:
            run["good_s"] += now - run["at"]
        run["at"], run["to"], run["soc1"] = now, int(now), soc

    def _end_run(self, now: float) -> None:
        run, self._run = self._run, None
        if run and not run["bad"] and now - run["from"] >= RUN_MIN_S:
            self.runs.append({"action": run["action"], "from": run["from"], "to": int(now), "soc0": run["soc0"], "soc1": run.get("soc1")})
            del self.runs[:-MAX_LIST * KEEP_DAYS]

    # -- the plan itself --
    def note_plan(self, now: float, items: list[dict[str, Any]], soc: Optional[float], prices: Any, settings: Any) -> None:
        """Remember what was planned and log a real change of it, with what
        caused it: new prices, a setting, or else the forecast."""
        for side, kinds in (("buy", BUY_KINDS), ("sell", SELL_KINDS)):
            new, ref = sessions(items, kinds), self._plan.get(side)
            what = self._difference(now, side, ref, new, soc)
            if what in (None, "done"):
                self._pending.pop(side, None)
                if what is None and ref and new:
                    # what was announced stays the reference: a slow drift adds up to a change
                    self._plan[side] = {**ref, "start": new["start"], "stop": new["stop"], "prices": prices, "settings": settings}
                elif new:
                    self._plan[side] = {**new, "prices": prices, "settings": settings}
                else:
                    self._plan.pop(side, None)
                continue
            wait = self._pending.get(side)
            if wait is None or wait["what"] != what:
                why = ("settings" if ref.get("settings") != settings else "prices" if ref.get("prices") != prices else "forecast")
                wait = self._pending[side] = {"what": what, "since": now, "why": why}
            if now - wait["since"] < STABLE_S:
                continue
            self._pending.pop(side)
            self._log_change(now, side, what, wait["why"], ref, new)
            if new:
                self._plan[side] = {**new, "prices": prices, "settings": settings}
            else:
                self._plan.pop(side, None)

    def forget_plan(self) -> None:
        """The capacity test pauses the plans: afterwards it's a new one."""
        self._plan, self._pending = {}, {}

    @staticmethod
    def _same(ref: dict[str, Any], new: dict[str, Any]) -> bool:
        return new["start"] <= ref["stop"] + SESSION_GAP_S

    def _difference(self, now: float, side: str, ref: Optional[dict[str, Any]], new: Optional[dict[str, Any]],
                    soc: Optional[float]) -> Optional[str]:
        if not ref:
            return None
        begun = now >= ref["start"]
        done = now >= ref["stop"] or (begun and soc is not None and ref.get("soc") is not None and
                                      (soc >= ref["soc"] - DONE_SOC if side == "buy" else soc <= ref["soc"] + DONE_SOC))
        if done:
            return "done"
        if new is None:
            return "dropped"
        if not begun and abs(new["start"] - ref["start"]) >= CHANGE_START_S:
            return "moved"
        if begun and not self._same(ref, new):
            return "dropped"
        if ref.get("soc") is not None and new.get("soc") is not None and abs(new["soc"] - ref["soc"]) >= CHANGE_SOC:
            return "amount"
        return None

    def _log_change(self, now: float, side: str, what: str, why: str, ref: dict[str, Any], new: Optional[dict[str, Any]]) -> None:
        entry = {"at": int(now), "side": side, "what": what, "why": why,
                 "soc0": ref.get("soc"), "soc1": (new or {}).get("soc"),
                 "start0": int(ref["start"]), "start1": int(new["start"]) if new else None}
        last = next((c for c in reversed(self.changes) if c["side"] == side), None)
        if last and now - last["at"] <= CHANGE_JOIN_S and last["what"] == what and new:
            # still settling: one line, from what it was at first
            self.changes.remove(last)
            entry.update(soc0=last["soc0"], start0=last["start0"])
            if (what == "amount" and None not in (entry["soc0"], entry["soc1"]) and abs(entry["soc1"] - entry["soc0"]) < CHANGE_SOC
                    or what == "moved" and abs(entry["start1"] - entry["start0"]) < CHANGE_START_S):
                return
        self.changes.append(entry)
        del self.changes[:-MAX_LIST * KEEP_DAYS]

    # -- the card --
    def _prune(self, now: float) -> None:
        oldest = now - KEEP_S if self.keep_from is None else min(now - KEEP_S, self.keep_from)
        self.events = [e for e in self.events if e["to"] is None or e["to"] > oldest]
        self.runs = [r for r in self.runs if r["to"] > oldest]
        self.changes = [c for c in self.changes if c["at"] > oldest]
        while len(self.samples) > DAY_SAMPLES and self.samples[0][0] <= oldest:
            self.samples.popleft()

    def seen(self) -> None:
        for e in self.events:
            e["seen"] = True

    def attribute(self) -> Optional[dict[str, Any]]:
        """None: nothing to show (not sending, or nothing to check it with)."""
        if not self.usable:
            return None
        # a day of it, also when more is kept
        oldest = (self._last or 0) - KEEP_S
        events = [e for e in self.events if e["to"] is None or e["to"] > oldest][-MAX_LIST:]
        runs = [r for r in self.runs if r["to"] > oldest][-MAX_LIST:]
        changes = [c for c in self.changes if c["at"] > oldest][-MAX_LIST:]
        problem = any(e["to"] is None or not e["seen"] for e in events)
        run = self._run
        # (as of 2026.12.24.7) the charge or sale that's going on now; one that went wrong is an event
        now = {k: run.get(k) for k in ("action", "from", "soc0", "soc1")} if run and not run["bad"] else None
        return {"state": "problem" if problem else "ok", "now": now, "events": [dict(e) for e in events],
                "runs": [dict(r) for r in runs], "changes": [dict(c) for c in changes]}
