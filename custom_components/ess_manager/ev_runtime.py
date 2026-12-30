"""The electric car's live state (as of 2026.10.11): the card's edits, the
running session and the finished ones, kept in the coordinator's store, and
each cycle's session list + EV forecast. Pure Python (no Home Assistant
imports) so tests/test_pipeline.py can run it; the coordinator reads the
charger's power and energy and passes them in.

Session ids: "h:YYYY-MM-DDTHH" for a predicted session (its local start
hour, see ev.session_key) and "m:<hex>" for a manual one.
"""
from __future__ import annotations

import uuid
from datetime import datetime, time, timedelta, tzinfo
from typing import Any, Optional

from . import ev, ev_charger as evc, ev_notify as evn

# The charger counts as charging above this power (W) ...
RUNNING_W = 50.0
# ... and the session as finished once it has been below it this long.
STOP_AFTER = 10 * 60
# A charge that starts up to this long before a session's start belongs to it
# (2 hours as of 2026.10.29).
EARLY = 2 * ev.HOUR
# switched on (Manual, on) but nothing going in this long while still plugged
# in = the car is full, for the state-of-charge correction (as of 2026.10.35)
SOC_IDLE = 15 * 60
# Finished ids, past overrides and past manual sessions are forgotten after:
KEEP = 2 * 24 * ev.HOUR

# The morning question about the day's planned sessions (Victron charger)
MORNING_HOUR = 9

# The fields the card may set on a session.
EDIT_FIELDS = ("start", "kwh", "mode", "current_a", "car", "start_soc", "target_soc", "enabled", "deadline")
# the car stopped charging itself with at least this much left by the sums - and
# this share of what was needed (as of 2026.11.21): shown, a lower limit in the car?
STOPPED_EARLY_KWH = 1.0
STOPPED_EARLY_SHARE = 0.1
# what the car really takes against the current asked for (as of 2026.12.22):
# the mean over SPEED_BLOCK, from SPEED_SETTLE after a change on
SPEED_BLOCK = 15 * 60
SPEED_SETTLE = 2 * 60
SPEED_MIN = 5             # cycles measured in it at least
SPEED_GAP = 5 * 60        # nothing measured this long (a restart): a new block
SPEED_FULL = 0.95         # from here on it's the current's own power
SPEED_SLOW = 0.75         # under it the car clearly takes less than asked
SPEED_LOG = 150           # blocks kept for the diagnostics


def _floor_hour(epoch: int) -> int:
    return epoch - epoch % ev.HOUR


def _clean_edit(fields: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in EDIT_FIELDS:
        if key not in fields:
            continue
        value = fields[key]
        if key == "start" and value is not None:
            value = _floor_hour(int(value))
        elif key in ("kwh", "start_soc", "target_soc", "current_a") and value is not None:
            value = max(float(value), 0.0)
            if key in ("start_soc", "target_soc"):
                value = min(value, 100.0)
        elif key == "mode" and value not in ev.MODES:
            continue
        elif key == "deadline" and value is not None:
            value = int(value) - int(value) % 900
        elif key == "enabled":
            value = bool(value)
        out[key] = value
    return out


# -- the Victron charger (as of 2026.10.27) --------------------------------------
def _token() -> str:
    return uuid.uuid4().hex[:8]


class _VictronMixin:
    """Bolted onto EvRuntime below: the conversation with the phone when a
    car is plugged in, the plan for it, and the morning questions."""

    flow: Optional[dict[str, Any]]
    morning: dict[str, dict[str, Any]]
    morning_day: Optional[str]
    outbox: list[dict[str, Any]]
    ctx: dict[str, Any]
    manual: list[dict[str, Any]]
    done: dict[str, int]
    running: Optional[dict[str, Any]]

    # -- sending ---------------------------------------------------------------
    def _tag(self, sid: Optional[str] = None) -> str:
        entry = self.ctx.get("entry_id", "")
        return f"ess_ev_{entry}" if sid is None else f"ess_ev_morning_{entry}_{sid.replace(':', '_')}"

    def _send(self, message: str, actions: Optional[list[dict[str, Any]]] = None, sid: Optional[str] = None) -> None:
        if not self.ctx.get("notify"):
            return
        self.outbox.append({"payload": evn.payload(self.ctx["language"], message, self._tag(sid), actions)})

    def _clear(self, sid: Optional[str] = None) -> None:
        if self.ctx.get("notify"):
            self.outbox.append({"payload": evn.clear(self._tag(sid))})

    def _t(self, key: str, **values: Any) -> str:
        return evn.t(self.ctx["language"], key, **values)

    def _car(self, car_id: Optional[str]) -> Optional[dict[str, Any]]:
        cars = self.ctx.get("cars") or []
        if car_id:
            return next((c for c in cars if c.get("id") == car_id), None)
        return cars[0] if len(cars) == 1 else None

    # -- the questions ------------------------------------------------------------
    def _ask(self, step: str, bad: bool = False) -> None:
        flow = self.flow
        assert flow is not None
        flow["step"] = step
        entry, token, lg = self.ctx["entry_id"], flow["token"], self.ctx["language"]
        prefix = self._t("bad") if bad else ""
        if step == "car":
            cars = self.ctx.get("cars") or []
            if len(cars) <= evn.MAX_BUTTONS:
                self._send(prefix + self._t("which_car"), evn.buttons(entry, token, [(f"car={c['id']}", c["name"]) for c in cars]))
            else:
                listing = "\n".join(f"{i}. {c['name']}" for i, c in enumerate(cars, 1))
                self._send(prefix + self._t("which_car_typed", list=listing), evn.reply(entry, token, "car", lg, "ph_car"))
        elif step == "choice":
            car = self._car(flow.get("car"))
            text = self._t("connected", car=car["name"]) if car else self._t("connected_nocar")
            self._send(prefix + text, evn.buttons(entry, token, [
                (f"choice={evc.CHOICE_ASAP}", self._t("asap")),
                (f"choice={evc.CHOICE_CALM}", self._t("calm")),
                (f"choice={evc.CHOICE_DEADLINE}", self._t("deadline")),
            ]))
        elif step == "day":
            # four buttons (as of 2026.10.31): an iPhone shows them all,
            # Android the first three
            now_epoch = int(self.ctx.get("now") or flow.get("since") or 0)
            self._send(prefix + self._t("day"), evn.buttons(entry, token, [
                (f"day={d}", evn.day_name(lg, evc.DAY_OFFSET[d], now_epoch, self.ctx["tz"], True) if d in evc.DAY_OFFSET else self._t(d))
                for d in evc.DAYS
            ]))
        elif step in ("hour", "hour_past"):
            flow["step"] = "hour"
            now_epoch = int(self.ctx.get("now") or flow.get("since") or 0)
            offset = evc.DAY_OFFSET.get(flow.get("day") or evc.DAY_TODAY, 0)
            self._send(self._t(step, day=evn.day_name(lg, offset, now_epoch, self.ctx["tz"])), evn.reply(entry, token, "hour", lg, "ph_hour"))
        elif step == "confirm":
            car = self._car(flow.get("car"))
            what = self._plan_words()
            need = flow.get("need_kwh")
            kwh = f"{float(need):g}" if need is not None else "?"
            name = car["name"] if car else self._t("title")
            target = flow.get("target_soc") if flow.get("target_soc") is not None else (car or {}).get("target_soc")
            ok = evn.buttons(entry, token, [("ok=1", self._t("yes")), ("change=1", self._t("other"))])
            if car and car.get("capacity_kwh") and target is not None:
                # (as of 2026.11.21) the state of charge, not kWh - that's what the car shows: the
                # one the plan assumes to check (Yes), or asked; the answer replaces the kWh
                soc = flow.get("soc")
                cap = ev.charge_capacity(car)
                if soc is None and need is not None and cap:
                    soc = max(float(target) - float(need) / float(cap) * 100.0, 0.0)
                if soc is not None:
                    self._send(prefix + self._t("adopted_soc", car=name, plan=what, target=f"{float(target):g}",
                                                soc=f"{round(float(soc)):d}"),
                               evn.reply(entry, token, "asoc", lg, "ph_soc", "give_soc") + ok)
                else:
                    self._send(prefix + self._t("adopted_soc_ask", car=name, plan=what, target=f"{float(target):g}"),
                               evn.reply(entry, token, "asoc", lg, "ph_soc", "give_soc")
                               + evn.buttons(entry, token, [("change=1", self._t("other"))]))
            else:
                self._send(self._t("adopted", car=name, plan=what, kwh=kwh), ok)
        elif step == "soc":
            self._send(prefix + self._t("soc"), evn.reply(entry, token, "soc", lg, "ph_soc"))
        elif step == "kwh":
            self._send(prefix + self._t("kwh"), evn.reply(entry, token, "kwh", lg, "ph_kwh"))

    def _plan_words(self) -> str:
        flow = self.flow or {}
        choice = flow.get("choice")
        lg, tz = self.ctx["language"], self.ctx["tz"]
        if choice == evc.CHOICE_DEADLINE:
            return self._t("w_deadline", t=evn.clock(flow.get("deadline"), tz, int(flow.get("since") or 0), lg))
        return self._t({evc.CHOICE_SOLAR: "w_solar", evc.CHOICE_CALM: "w_calm"}.get(choice, "w_asap"))

    def _ask_amount(self) -> None:
        car = self._car((self.flow or {}).get("car"))
        self._ask("soc" if car and car.get("capacity_kwh") else "kwh")

    # -- plug in / out ------------------------------------------------------------------
    def _victron_track(self, sessions: list[dict[str, Any]], connected: bool, status: Optional[str], energy_kwh: Optional[float], now_epoch: int, typical_kwh: float) -> bool:
        """Follow the charger: a car plugged in starts a session and the
        questions; unplugged ends it. True when the session list changed."""
        flow = self.flow
        if flow and not connected:
            start = flow.get("energy_start")
            last = energy_kwh if energy_kwh is not None else flow.get("last_energy")
            # unplugged when the charger's Status went to "disconnected"
            off = int(self.ctx.get("status_since") or now_epoch)
            if not int(flow.get("since") or 0) < off <= now_epoch:
                off = now_epoch
            if not flow.get("charging_seen"):
                # unplugged without ever really charging (as of 2026.10.37):
                # no session after all - the planned sessions it took over come
                # back, nothing goes into the log
                for sid in flow.get("covered") or []:
                    self.done.pop(sid, None)
                self.manual = [m for m in self.manual if m["id"] != flow["sid"]]
                self.rest_charger = True
                if self.running and self.running.get("id") == flow["sid"]:
                    self.running = None
                self.flow = None
                self._clear()
                return True
            kwh_in = round(max(float(last) - float(start), 0.0), 2) if start is not None and last is not None else 0.0
            # a finished session stays on the card as "completed" for 6 hours
            # after unplugging (as of 2026.10.37; up to then it was gone at once)
            self.finished[flow["sid"]] = {"at": off, "kwh": kwh_in}
            # the plug-in log (as of 2026.10.29): what this connection was
            self.log.append({
                "car": flow.get("car"),
                "on": int(flow.get("since") or now_epoch),
                "off": off,
                "kwh": kwh_in,
                "choice": flow.get("choice"),
                "deadline": flow.get("deadline") if flow.get("choice") == evc.CHOICE_DEADLINE else None,
                "soc": flow.get("soc"),
            })
            self.log = [c for c in self.log if now_epoch - int(c.get("on", 0)) < ev.LOG_DAYS * 86400]
            self.done[flow["sid"]] = now_epoch
            # sessions you added while it was plugged in that waited for it
            # start when it's unplugged (as of 2026.10.36), so the next car
            # plugged in takes them over
            keep_from = self._keep_from()
            for m in self.manual:
                if m["id"] != flow["sid"] and keep_from is not None and keep_from <= int(m["start"]) < off:
                    m["start"] = _floor_hour(off)
            # the charger back to rest (manual, off): see ev_charger.REST_TARGET
            self.rest_charger = True
            if self.running and self.running.get("id") == flow["sid"]:
                self.running = None
            self.flow = None
            self._clear()
            return True
        if flow or not connected:
            if flow is None:
                return False
            flow["last_energy"] = energy_kwh
            # the session only really starts when the charger says "charging"
            # and power goes in (as of 2026.10.37): after plugging in the
            # charger passes "waiting for start" and even "charged" first -
            # that "charged" ended the session before it began
            if status == evc.STATUS_CHARGING_NOW and (self.ctx.get("power_w") or 0.0) > evc.CHARGING_W:
                if not flow.get("charging_seen"):
                    flow["charging_seen"] = now_epoch
            if status == evc.STATUS_CHARGED and flow.get("choice") is not None and flow.get("charging_seen"):
                if not flow.get("done"):
                    # (as of 2026.11.21) the car stopped well short of the goal: its own limit?
                    flow["stopped_early"] = self._stopped_early()
                flow["done"] = True
            self._victron_sample(status, now_epoch)
            healed = self._victron_heal(now_epoch, energy_kwh, typical_kwh)
            return self._victron_external(status) or healed
        # a car plugged in: a new session; planned ones it overlaps go - the
        # first one's plan is taken over, whether somebody set it or it's
        # predicted (from the plug-in log or the charging energy - as of
        # 2026.10.31); without one ESS Manager doesn't start anything
        hour = _floor_hour(now_epoch)
        expected = None
        adopt = None
        covered: list[str] = []
        # (as of 2026.12.24.11) plugging in is the answer to an open proposal too,
        # after the sessions that are in the planning already
        for s in sorted(sessions, key=lambda x: (bool(x.get("proposed")), abs(int(x["start"]) - now_epoch))):
            if s.get("running"):
                continue
            start = int(s["start"])
            end = max(int(s.get("end") or 0), start + ev.START_GRACE, int(s.get("deadline") or 0))
            # (as of 2026.11.48) a session predicted from the plug-in log is taken
            # over from the earliest plug-in of its block on (`plug_from`)
            early = min(start - EARLY, int(s.get("plug_from") or start))
            if early <= now_epoch < end:
                if expected is None:
                    expected = s.get("kwh")
                # every planned or predicted session counts (as of 2026.10.31;
                # up to then not the ones predicted from the charging energy)
                if adopt is None and s.get("enabled", True):
                    adopt = s
                self.done[s["id"]] = now_epoch
                covered.append(s["id"])
        cars = self.ctx.get("cars") or []
        sid = "m:" + uuid.uuid4().hex[:10]
        self.manual.append({
            "id": sid,
            "start": hour,
            "kwh": round(float(expected or typical_kwh), 2),
            "mode": ev.MODE_SOLAR,
            "current_a": None,
            "car": cars[0]["id"] if len(cars) == 1 else None,
            "start_soc": None,
            "target_soc": None,
            "enabled": True,
            "auto": True,
            "victron": True,
        })
        self.running = {"id": sid, "energy_start": energy_kwh, "low_since": None}
        self.flow = {
            "sid": sid, "token": _token(), "step": None, "since": now_epoch,
            "car": cars[0]["id"] if len(cars) == 1 else None,
            "choice": None, "day": None, "deadline": None, "need_kwh": None, "soc": None,
            "energy_at_need": energy_kwh, "last_energy": energy_kwh, "energy_start": energy_kwh,
            "windows": [], "quarters": [], "applied": {},
            "plan": None, "done": False, "announce": False,
            # the sessions it took over / dropped at plug-in (back when it's
            # unplugged without charging) and since when it really charges
            "covered": covered, "charging_seen": None,
        }
        if status == evc.STATUS_CHARGING_NOW and (self.ctx.get("power_w") or 0.0) > evc.CHARGING_W:
            self.flow["charging_seen"] = now_epoch  # charging the moment it's seen plugged in
        if adopt is not None and (adopt.get("car") or len(cars) <= 1):
            self._adopt(adopt, now_epoch)
            return True
        self._victron_external(status)
        if len(cars) > 1:
            self._ask("car")
        else:
            self._ask("choice")
        return True

    def _adopt(self, s: dict[str, Any], now_epoch: int) -> None:
        """Take over a planned session's plan at plug-in (as of 2026.10.29):
        it's active right away, and the phone only asks whether it's right."""
        flow = self.flow
        assert flow is not None
        if s.get("car"):
            self._apply_car(self._car(s["car"]) or {"id": s["car"]})
        mode = s.get("mode")
        min_a, max_a = float(self.ctx.get("min_a") or 6), float(self.ctx.get("max_a") or 16)
        if mode == ev.MODE_DEADLINE and s.get("deadline") and int(s["deadline"]) > now_epoch:
            choice = evc.CHOICE_DEADLINE
        elif mode == ev.MODE_SOLAR:
            choice = evc.CHOICE_SOLAR
        elif float(s.get("current_a") or max_a) <= min_a:
            choice = evc.CHOICE_CALM
        else:
            choice = evc.CHOICE_ASAP
        self._apply_choice(choice)
        if choice == evc.CHOICE_DEADLINE:
            tz = self.ctx["tz"]
            dl = int(s["deadline"])
            days = (datetime.fromtimestamp(dl, tz).date() - datetime.fromtimestamp(now_epoch, tz).date()).days
            flow["day"] = {0: evc.DAY_TODAY, 1: evc.DAY_TOMORROW}.get(days, evc.DAY_AFTER)
            flow["deadline"] = dl
        current = s.get("current_a")
        if choice in (evc.CHOICE_ASAP, evc.CHOICE_CALM) and current and min_a < float(current) < max_a:
            flow["current_a"] = int(current)
            session = self._session(flow["sid"])
            if session is not None:
                session["current_a"] = int(current)
        kwh = float(s.get("kwh") or 0.0)
        if kwh > 0:
            # a start SOC you set on the card counts for the correction; a
            # predicted one doesn't (as of 2026.10.35)
            self._apply_need(kwh, s.get("start_soc"), s.get("target_soc"),
                             measured=s.get("label") in (ev.LABEL_EDITED, ev.LABEL_MANUAL))
        flow["adopted"] = s["id"]
        flow["announce"] = False
        self._ask("confirm")

    def _victron_sample(self, status: Optional[str], now_epoch: int) -> None:
        """The state-of-charge correction (as of 2026.10.35): a charge with a
        state of charge you gave that the car finishes while still plugged
        in - the charger says "charged", or it's switched on (Manual, on) but
        nothing has gone in for SOC_IDLE seconds - is a sample: the energy
        that went in since the state of charge was given against what it
        said was needed."""
        flow = self.flow
        if not flow or flow.get("need_raw") is None or flow.get("sampled") or flow.get("choice") is None:
            return
        if not flow.get("charging_seen"):
            return  # (as of 2026.10.37) a "charged" before it really charged isn't full
        start, last = flow.get("energy_at_need"), flow.get("last_energy")
        if start is None or last is None:
            return
        actual = max(float(last) - float(start), 0.0)
        how = None
        if status == evc.STATUS_CHARGED:
            how = "charged"
        else:
            applied = flow.get("applied") or {}
            switched_on = applied.get("charge") is True and applied.get("mode") == evc.MODE_MANUAL
            idle = (self.ctx.get("power_w") or 0.0) <= evc.CHARGING_W and status not in evc.STATUS_CHARGING
            if switched_on and idle and actual > 0.5:
                if flow.get("idle_since") is None:
                    flow["idle_since"] = now_epoch
                elif now_epoch - int(flow["idle_since"]) >= SOC_IDLE:
                    how = "idle"
            else:
                flow["idle_since"] = None
        if how is None:
            return
        flow["sampled"] = True
        car_id = flow.get("car") or ((self.ctx.get("cars") or [{}])[0].get("id") if len(self.ctx.get("cars") or []) == 1 else None)
        if car_id is None:
            return
        planned = float(flow["need_raw"])
        efficiency = ev.car_efficiency(self._car(car_id))
        used, why = ev.soc_sample_used(self.soc_samples, car_id, planned, actual, efficiency)
        self.soc_samples.append({
            "car": car_id, "at": now_epoch, "soc": flow.get("soc"), "target": flow.get("target_soc"),
            # planned: into the battery by the state of charge; actual: what the
            # charger delivered; ratio: the correction on top of the efficiency
            "planned": round(planned, 2), "actual": round(actual, 2), "efficiency": round(efficiency * 100, 1),
            "ratio": round(actual * efficiency / planned, 3) if planned > 0 else None,
            "how": how, "used": used, "why": why,
        })
        self.soc_samples = self.soc_samples[-ev.SOC_SAMPLES_KEEP:]

    def _victron_external(self, status: Optional[str]) -> bool:
        """Without a choice yet: the charger charging by itself (started on
        the charger, its auto start, a schedule) is "now, at the current it's
        set to" - left alone and forecast like that (as of 2026.10.28)."""
        flow = self.flow
        if not flow or flow.get("choice") is not None:
            return False
        if not evc.charging_by_itself(self.ctx.get("power_w"), status, self.ctx.get("mode")):
            return False
        session = self._session(flow["sid"])
        min_a, max_a = float(self.ctx.get("min_a") or 6), float(self.ctx.get("max_a") or 16)
        current = self.ctx.get("set_current")
        if current is None and self.ctx.get("power_w"):
            current = ev.current_for_power(float(self.ctx["power_w"]) / 1000.0, int(self.ctx.get("phases") or 3), min_a, max_a)
        current = int(min(max(float(current or max_a), min_a), max_a))
        changed = not flow.get("external")
        flow["external"] = True
        if session is not None and (session.get("mode") != ev.MODE_FIXED or session.get("current_a") != current):
            session.update({"mode": ev.MODE_FIXED, "current_a": current})
            changed = True
        return changed

    def _victron_heal(self, now_epoch: int, energy_kwh: Optional[float], typical_kwh: float) -> bool:
        """The plugged-in car's session and its running mark must be there
        while it's plugged in (as of 2026.10.28: up to then removing it on
        the card, or a lost running mark, dropped it from the list - no plan
        panel on the card, nothing in the forecast). True when repaired."""
        flow = self.flow
        assert flow is not None
        changed = False
        if self._session(flow["sid"]) is None:
            choice = flow.get("choice")
            fixed = choice in (evc.CHOICE_ASAP, evc.CHOICE_CALM)
            self.manual.append({
                "id": flow["sid"],
                "start": _floor_hour(int(flow.get("since") or now_epoch)),
                "kwh": round(float(flow.get("need_kwh") or typical_kwh), 2),
                "mode": ev.MODE_FIXED if fixed else ev.MODE_SOLAR,
                "current_a": (self.ctx.get("max_a") if choice == evc.CHOICE_ASAP else self.ctx.get("min_a")) if fixed else None,
                "car": flow.get("car"),
                "start_soc": None,
                "target_soc": None,
                "enabled": True,
                "auto": True,
                "victron": True,
                "plan": choice,
            })
            changed = True
        if not self.running or self.running.get("id") != flow["sid"]:
            start = flow.get("energy_start")
            self.running = {"id": flow["sid"], "energy_start": start if start is not None else energy_kwh, "low_since": None}
            changed = True
        self.done.pop(flow["sid"], None)
        return changed

    def _session(self, sid: str) -> Optional[dict[str, Any]]:
        return next((s for s in self.manual if s["id"] == sid), None)

    # -- answers ----------------------------------------------------------------------
    # -- shared by the phone and the card ------------------------------------------------
    def _apply_car(self, car: dict[str, Any]) -> None:
        flow = self.flow
        assert flow is not None
        flow["car"] = car["id"]
        session = self._session(flow["sid"])
        if session is not None:
            session["car"] = car["id"]

    def _apply_choice(self, value: str) -> None:
        flow = self.flow
        assert flow is not None
        flow["choice"] = value
        flow["done"] = False
        flow["slow_told"] = False      # a new plan is told about again (as of 2026.12.22)
        flow["stopped_early"] = None
        flow["external"] = False
        flow["current_a"] = None
        # a choice (again) is a new instruction for the charger, also where
        # it's what was sent before and changed on the charger since
        flow["applied"] = {}
        session = self._session(flow["sid"])
        if session is not None:
            if value in (evc.CHOICE_DEADLINE, evc.CHOICE_SOLAR):
                session.update({"mode": ev.MODE_SOLAR, "current_a": None})
            else:
                max_a, min_a = self.ctx["max_a"], self.ctx["min_a"]
                session.update({"mode": ev.MODE_FIXED, "current_a": max_a if value == evc.CHOICE_ASAP else min_a})
            session["plan"] = value

    def _deadline(self, day: Optional[str], hm: tuple[int, int], now_epoch: int) -> int:
        tz = self.ctx["tz"]
        today = datetime.fromtimestamp(now_epoch, tz).date()
        date = today + timedelta(days=evc.DAY_OFFSET.get(day or evc.DAY_TODAY, 0))
        return int(datetime.combine(date, time(hm[0], hm[1]), tzinfo=tz).timestamp())

    def _apply_need(self, need: float, soc: Optional[float], target: Optional[float] = None, measured: Optional[bool] = None) -> None:
        flow = self.flow
        assert flow is not None
        car = self._car(flow.get("car"))
        flow["step"] = None
        flow["soc"] = soc
        flow["need_kwh"] = need
        flow["energy_at_need"] = flow.get("last_energy")
        # what the state of charge you gave says without the correction - the
        # sample's "planned" once the car is full (as of 2026.10.35); only for
        # a state of charge you gave, not for typed kWh
        cap = (car or {}).get("capacity_kwh")
        to = float(target) if target is not None else (car or {}).get("target_soc")
        if (soc is not None if measured is None else measured) and soc is not None and cap and to is not None:
            flow["need_raw"] = round(max(float(to) - float(soc), 0.0) / 100.0 * float(cap), 3)
        else:
            flow["need_raw"] = None
        flow["sampled"] = False
        flow["idle_since"] = None
        flow["announce"] = True
        flow["done"] = need <= 0
        flow["stopped_early"] = None
        session = self._session(flow["sid"])
        if session is not None:
            # the session counts from plugging in: what went in before the
            # answer plus what's still needed (its start SOC follows from
            # that, see ev.apply_car)
            start = (self.running or {}).get("energy_start") if (self.running or {}).get("id") == flow["sid"] else None
            last = flow.get("last_energy")
            before = max(float(last) - float(start), 0.0) if start is not None and last is not None else 0.0
            session["kwh"] = round(need + before, 2)
            session["start_soc"] = None
            if target is not None:
                session["target_soc"] = float(target)
            elif car and car.get("target_soc") is not None:
                session["target_soc"] = car["target_soc"]
        flow["target_soc"] = float(target) if target is not None else (car or {}).get("target_soc")

    # -- answers on the phone -------------------------------------------------------------
    def answer(self, token: str, what: str, reply_text: Optional[str], now_epoch: int) -> bool:
        """A tap or reply on the phone. True when something changed."""
        if self.ctx:
            self.ctx["now"] = now_epoch
        if what.startswith("m_"):
            return self._answer_morning(token, what, reply_text, now_epoch)
        flow = self.flow
        if not flow or token != flow.get("token"):
            return False
        key, _, value = what.partition("=")
        if key == "ok":
            flow["step"] = None
            flow["announce"] = True
            return True
        if key == "change":
            self._ask("car" if len(self.ctx.get("cars") or []) > 1 else "choice")
            return True
        if key == "asoc":
            # (as of 2026.11.21) the state of charge with a taken-over plan: its target stays
            car = self._car(flow.get("car"))
            soc = evc.parse_soc(reply_text)
            target = flow.get("target_soc")
            need = evc.needed_kwh(car, soc, target) if soc is not None else None
            if need is None:
                self._ask("confirm", bad=True)
                return False
            self._apply_need(need, soc, target, measured=True)
            return True
        if key == "car":
            car = self._car(value) if value else evc.match_car(reply_text, self.ctx.get("cars") or [])
            if car is None:
                self._ask("car", bad=True)
                return False
            self._apply_car(car)
            self._ask("choice")
            return True
        if key == "choice" and value in evc.CHOICES:
            self._apply_choice(value)
            if value == evc.CHOICE_DEADLINE:
                self._ask("day")
            elif flow.get("need_kwh") is None:
                self._ask_amount()
            else:
                flow["announce"] = True
            return True
        if key == "day" and value in evc.DAYS:
            flow["day"] = value
            if value == evc.DAY_ANY:
                flow["deadline"] = None
                self._ask_amount() if flow.get("need_kwh") is None else flow.update(announce=True)
            else:
                self._ask("hour")
            return True
        if key == "hour":
            hm = evc.parse_hour(reply_text)
            if hm is None:
                self._ask("hour")
                return False
            deadline = self._deadline(flow.get("day"), hm, now_epoch)
            if deadline <= now_epoch:
                self._ask("hour_past")
                return False
            flow["deadline"] = deadline
            self._ask_amount() if flow.get("need_kwh") is None else flow.update(announce=True)
            return True
        if key in ("soc", "kwh"):
            car = self._car(flow.get("car"))
            if key == "soc":
                soc = evc.parse_soc(reply_text)
                need = evc.needed_kwh(car, soc) if soc is not None else None
            else:
                soc = None
                need = evc.parse_kwh(reply_text)
            if need is None:
                self._ask(key, bad=True)
                return False
            self._apply_need(need, soc)
            return True
        return False

    # -- the same on the card (as of 2026.10.27) ---------------------------------------------
    def set_plan(self, fields: dict[str, Any], now_epoch: int) -> None:
        """The plugged-in car's plan in one go, from the EV card (service
        ess_manager.ev_charge_plan): car, choice (asap / calm / deadline),
        day (today / tomorrow / after / any) and hour ("HH:MM") for a deadline, and
        soc (%) or kwh. What isn't given stays as it was (a SOC or kWh that
        is already known can be left out). The open question on the phone
        is withdrawn; the end time comes as a notification like after an
        answer there. Raises ValueError with what's missing."""
        flow = self.flow
        if not flow:
            raise ValueError("No car is plugged in")
        cars = self.ctx.get("cars") or []
        car = None
        if fields.get("car"):
            car = self._car(fields["car"])
            if car is None:
                raise ValueError(f"No car {fields['car']}")
        elif flow.get("car"):
            car = self._car(flow["car"])
        elif len(cars) > 1:
            raise ValueError("Pick the car")
        else:
            car = self._car(None)
        choice = fields.get("choice") or flow.get("choice")
        if choice not in evc.CHOICES:
            raise ValueError("Pick as fast as possible, slowly or full by a time")
        day = fields.get("day") or flow.get("day")
        deadline = flow.get("deadline")
        if choice == evc.CHOICE_DEADLINE:
            if day not in evc.DAYS:
                raise ValueError("Pick the day: today, tomorrow, the day after or doesn't matter")
            if day == evc.DAY_ANY:
                deadline = None
            elif fields.get("hour") is not None or deadline is None or fields.get("day"):
                hm = evc.parse_hour(fields.get("hour"))
                if hm is None:
                    raise ValueError("Give the time it should be full")
                deadline = self._deadline(day, hm, now_epoch)
                if deadline <= now_epoch:
                    raise ValueError("That time has passed")
        target = fields.get("target_soc")
        if target is not None and not 0 <= float(target) <= 100:
            raise ValueError("The target is 0-100 %")
        need = soc = None
        if fields.get("soc") is not None:
            soc = float(fields["soc"])
            if not 0 <= soc <= 100:
                raise ValueError("The state of charge is 0-100 %")
            need = evc.needed_kwh(car, soc, target)
            if need is None:
                raise ValueError("This car has no battery size: give the kWh")
        elif fields.get("kwh") is not None:
            need = float(fields["kwh"])
            if not 0 < need <= 250:
                raise ValueError("The energy is 0-250 kWh")
        elif flow.get("need_kwh") is None and choice != evc.CHOICE_SOLAR:
            raise ValueError("Give the car's state of charge" if car and car.get("capacity_kwh") else "Give the kWh to charge")
        amps = fields.get("current_a")
        if amps is not None:
            lo, hi = float(self.ctx.get("min_a") or 6), float(self.ctx.get("max_a") or 16)
            amps = int(round(min(max(float(amps), lo), hi)))
        # all checked: apply
        if car is not None:
            self._apply_car(car)
        self._apply_choice(choice)
        flow["day"] = day if choice == evc.CHOICE_DEADLINE else None
        flow["deadline"] = deadline if choice == evc.CHOICE_DEADLINE else None
        if need is not None:
            self._apply_need(need, soc, target)
        if amps is not None and choice in (evc.CHOICE_ASAP, evc.CHOICE_CALM):
            flow["current_a"] = amps
            session = self._session(flow["sid"])
            if session is not None:
                session["current_a"] = amps
        flow["step"] = None
        flow["announce"] = True
        # the phone's buttons go stale; its open question goes away
        flow["token"] = _token()
        self._clear()

    def _soc_now(self) -> Optional[float]:
        """The car's state of charge now: the one given plus what went in since."""
        flow = self.flow or {}
        car = self._car(flow.get("car"))
        cap = ev.charge_capacity(car)  # with the correction factor (as of 2026.10.35)
        if flow.get("soc") is None or not cap:
            return None
        start, last = flow.get("energy_at_need"), flow.get("last_energy")
        got = max(float(last) - float(start), 0.0) if start is not None and last is not None else 0.0
        return round(min(float(flow["soc"]) + got / float(cap) * 100.0, 100.0), 1)

    def _stopped_early(self) -> Optional[dict[str, Any]]:
        """The car stopped charging itself while the sums still had a good
        part to go (as of 2026.11.21) - usually a lower charge limit in the
        car than the goal set here: {left_kwh, soc (estimated), target};
        None when it stopped about where expected."""
        flow = self.flow or {}
        left, need = self.need_left(), flow.get("need_kwh")
        if left is None or not need or left < STOPPED_EARLY_KWH or left < STOPPED_EARLY_SHARE * float(need):
            return None
        target = flow.get("target_soc")
        if target is None:
            target = (self._car(flow.get("car")) or {}).get("target_soc")
        return {"left_kwh": round(left, 1), "soc": self._soc_now(), "target": target}

    def need_left(self) -> Optional[float]:
        flow = self.flow or {}
        need = flow.get("need_kwh")
        if need is None:
            return None
        start, last = flow.get("energy_at_need"), flow.get("last_energy")
        got = max(float(last) - float(start), 0.0) if start is not None and last is not None else 0.0
        return max(float(need) - got, 0.0)

    def _battery(self, now_epoch: int, hour0: int, house_net: list[float], until: int) -> Optional[dict[str, Any]]:
        """What the house battery can give the car until `until` (as of
        2026.11.4) - see ev_charger.battery_option; None without its state."""
        b = self.ctx.get("battery")
        if not b:
            return None
        return evc.battery_option(now_epoch, hour0, house_net, until, b.get("level_kwh"), float(b.get("floor_kwh") or 0.0),
                                  float(b.get("capacity_kwh") or 0.0), float(b.get("max_discharge_kw") or 0.0),
                                  float(b.get("losses") or 1.0), b.get("night_max_discharge_kw"), self.ctx.get("tz"))

    def _plan_range(self, min_a: float, max_a: float) -> tuple[float, float, bool, float]:
        """The currents a "full by" plan may use, whether it counts on the sun
        and from what current on the sun is taken (as of 2026.11.21): a zappi
        has no current to set - its grid and battery windows run at Fast (the
        max). As of 2026.11.31 it's Stopped between them (its Eco+ chases the
        house battery, see ev_charger.zappi_mode), so its plan doesn't count
        on the sun: everything in grid or battery windows."""
        if self.ctx.get("charger") == evc.CHARGER_ZAPPI:
            return max_a, max_a, False, min_a
        return min_a, max_a, True, min_a

    # -- what the car really takes (as of 2026.12.22) -------------------------------------
    def _share(self) -> float:
        """The share of the asked current's power the car really takes, 1 as
        long as it isn't measured."""
        return min(max(float((self.flow or {}).get("share") or 1.0), 0.1), 1.0)

    def _speed(self, now_epoch: int, phases: int, min_a: float, max_a: float) -> None:
        """Measure it while ESS Manager has the charger on a current (Manual):
        per quarter of an hour the mean power against what was asked. The plans
        count with it (`_share`), so a slow car is given a higher current
        early, and `_slow_notice` knows when that doesn't help either. A car
        that takes nothing at all says nothing about its speed: `no_power`."""
        flow = self.flow
        assert flow is not None
        target = evc.charger_target(flow, now_epoch, min_a, max_a) if self.ctx.get("auto", True) else None
        power = self.ctx.get("power_w")
        stopped = self.ctx.get("charge_on") is False and (flow.get("applied") or {}).get("charge") is True   # by hand
        if (target is None or target["mode"] != evc.MODE_MANUAL or power is None or stopped or self.ctx.get("blocked")
                or self.ctx.get("status") == evc.STATUS_CHARGED):
            flow["speed"] = None
            flow["idle_from"], flow["no_power"] = None, False
            return
        amps = int(target.get("current") or max_a)
        block = flow.get("speed")
        if not block or not 0 <= now_epoch - block["at"] <= SPEED_GAP:
            flow["speed"] = {"a": amps, "from": now_epoch + SPEED_SETTLE, "settled": now_epoch + SPEED_SETTLE,
                             "at": now_epoch, "sum": 0.0, "asked": 0.0, "n": 0, "idle": 0}
            return
        block["at"] = now_epoch
        if block["a"] != amps:
            # another current: the block goes on (a plan that lags behind raises it
            # often), only the change itself isn't measured
            block["a"], block["settled"] = amps, now_epoch + SPEED_SETTLE
        taking = float(power) > evc.CHARGING_W
        if taking:
            flow["idle_from"], flow["no_power"] = None, False
        elif now_epoch >= block["settled"]:
            flow["idle_from"] = flow.get("idle_from") or now_epoch
            flow["no_power"] = now_epoch - int(flow["idle_from"]) >= SPEED_BLOCK
        if now_epoch >= block["settled"]:
            # the speed only from when something goes in: a car that stopped isn't a slow one
            if taking:
                block["sum"] += float(power)
                block["asked"] += ev.power_kw(amps, phases) * 1000.0
                block["n"] += 1
            else:
                block["idle"] += 1
        cycles = block["n"] + block["idle"]
        if now_epoch - block["from"] < SPEED_BLOCK or cycles < SPEED_MIN:
            return
        if block["n"] >= SPEED_MIN and block["asked"] > 0:
            share = block["sum"] / block["asked"]
            flow["share"] = 1.0 if share >= SPEED_FULL else round(share, 4)
        mean, asked = block["sum"] / cycles, ev.power_kw(amps, phases) * 1000.0
        self.speed_log.append({
            "at": now_epoch, "asked_a": amps, "asked_kw": round(asked / 1000.0, 2), "kw": round(mean / 1000.0, 2), "idle_cycles": block["idle"],
            "why": target.get("why"), "mode": self.ctx.get("mode"), "status": self.ctx.get("status"),
            "set_current": self.ctx.get("set_current"), "deadline": flow.get("deadline"), "left_kwh": self.need_left(),
        })
        self.speed_log = self.speed_log[-SPEED_LOG:]
        flow["speed"] = {"a": amps, "from": now_epoch, "settled": now_epoch, "at": now_epoch, "sum": 0.0, "asked": 0.0, "n": 0, "idle": 0}

    def _slow(self) -> Optional[dict[str, Any]]:
        """The car takes clearly less than asked and isn't done in time because
        of it: {kw, asked_kw, reach_kwh, need_kwh}; kw 0: it takes nothing."""
        flow = self.flow or {}
        plan, left = flow.get("plan"), self.need_left()
        if (not plan or flow.get("done") or not flow.get("deadline") or left is None
                or left < max(STOPPED_EARLY_KWH, STOPPED_EARLY_SHARE * float(flow.get("need_kwh") or 0.0))):
            return None
        amps, phases = float(plan.get("current_a") or self.ctx["max_a"]), int(self.ctx["phases"])
        asked = ev.power_kw(amps, phases)
        if flow.get("no_power"):
            return {"kw": 0.0, "asked_kw": round(asked, 2), "reach_kwh": 0.0, "need_kwh": round(left, 1)}
        if self._share() >= SPEED_SLOW or not plan.get("tight") or float(plan.get("short_kwh") or 0.0) < STOPPED_EARLY_KWH:
            return None
        return {"kw": round(ev.power_kw(amps, phases, self._share()), 2), "asked_kw": round(asked, 2),
                "reach_kwh": round(float(plan["reach_kwh"]), 1), "need_kwh": round(left, 1)}

    def _slow_notice(self, now_epoch: int) -> None:
        """Tell it on the phone, once per plan."""
        flow = self.flow
        assert flow is not None
        flow["slow"] = slow = self._slow()
        if slow is None or flow.get("slow_told"):
            return
        flow["slow_told"] = True
        tz, lg = self.ctx["tz"], self.ctx["language"]
        self._send(self._t(
            "slow" if slow["kw"] > 0 else "slow_none", kw=evn.number(slow["kw"], lg), asked=evn.number(slow["asked_kw"], lg),
            deadline=evn.clock(flow["deadline"], tz, now_epoch, lg), reach=evn.number(slow["reach_kwh"], lg),
            kwh=evn.number(slow["need_kwh"], lg), end=evn.clock(flow["plan"].get("end"), tz, now_epoch, lg)))

    # -- each cycle: the plan, done, the announcement ------------------------------------
    def _victron_plan(self, now_epoch: int, hour0: int, house_net: list[float], phases: int, min_a: float, max_a: float) -> None:
        flow = self.flow
        if not flow:
            return
        left = self.need_left()
        if left is not None and left <= 0.05 and flow.get("choice") is not None:
            flow["done"] = True
        self._speed(now_epoch, phases, min_a, max_a)
        tz = self.ctx["tz"]
        lg = self.ctx["language"]
        plan = None
        if flow.get("choice") == evc.CHOICE_DEADLINE and left is not None and not flow.get("done"):
            prices = self.ctx.get("prices") or []
            price_start = int(self.ctx.get("price_start") or 0)
            deadline = flow.get("deadline") or (price_start + len(prices) * evc.UNIT)
            keep: list[int] = []
            keep_batt: list[int] = []
            quarter = now_epoch - now_epoch % evc.UNIT
            for a, b in flow.get("windows") or []:
                if a <= now_epoch < b:
                    keep = list(range(quarter, b, evc.UNIT))
            for a, b in flow.get("battery_windows") or []:
                if a <= now_epoch < b:
                    keep_batt = list(range(quarter, b, evc.UNIT))
            # its own speed, done an hour early (as of 2026.10.29); "doesn't
            # matter" has no time to keep a margin to
            margin = 0 if flow.get("deadline") is None else evc.DEADLINE_MARGIN
            running = keep or keep_batt
            plan_lo, plan_hi, sun, sun_lo = self._plan_range(min_a, max_a)
            # (as of 2026.11.57) done after the known prices: the known
            # quarters only up to the reference price of the last week, the
            # rest waits for the next day's prices - see plan_full_by_ref
            plan = evc.plan_full_by_ref(
                now_epoch, deadline, left, house_net, hour0, prices, price_start, phases, plan_lo, plan_hi,
                keep, ((flow.get("plan") or {}).get("current_a") if running else None), margin,
                battery=self._battery(now_epoch, hour0, house_net, deadline), keep_battery=keep_batt, sun=sun,
                sun_min_a=sun_lo, price_ref=self.ctx.get("price_ref"), price_later=self.ctx.get("price_later"),
                rate=self._share(),
            )
            flow["windows"] = plan["windows"]
            flow["quarters"] = plan["quarters"]
            flow["battery_windows"] = plan.get("battery_windows") or []
        else:
            flow["windows"] = []
            flow["quarters"] = []
            flow["battery_windows"] = []
        flow["plan"] = plan
        if not flow.get("announce"):
            self._slow_notice(now_epoch)
            return
        flow["announce"] = False
        need = flow.get("need_kwh") or 0.0
        choice = flow.get("choice")
        if choice in (evc.CHOICE_ASAP, evc.CHOICE_CALM):
            amps = flow.get("current_a") or (max_a if choice == evc.CHOICE_ASAP else min_a)
            kw = round(ev.power_kw(amps, phases, self._share()), 2)
            end = now_epoch + int((left or 0.0) / kw * 3600) if kw > 0 else None
            self._send(self._t("plan_" + choice, kw=f"{kw:g}", kwh=f"{need:g}", end=evn.clock(end, tz, now_epoch, lg)))
        elif choice == evc.CHOICE_SOLAR:
            self._send(self._t("plan_solar", kwh=f"{need:g}"))
        elif plan is not None:
            windows = evn.windows_text(plan["windows"], tz, now_epoch, lg)
            if plan.get("tight"):
                car = self._car(flow.get("car"))
                cap = ev.charge_capacity(car)
                reach = ""
                if cap and flow.get("soc") is not None:
                    reach = f" (± {round(float(flow['soc']) + plan['reach_kwh'] / float(cap) * 100):.0f}%)"
                self._send(self._t("plan_tight", deadline=evn.clock(plan["deadline"], tz, now_epoch, lg), kwh=f"{need:g}",
                                   reach=f"{plan['reach_kwh']:g}", pct=reach, end=evn.clock(plan["end"], tz, now_epoch, lg)))
            elif flow.get("deadline") is None:
                self._send(self._t("plan_any", kwh=f"{need:g}", windows=windows, end=evn.clock(plan["end"], tz, now_epoch, lg)))
            elif plan.get("wait_from"):
                # (as of 2026.11.57) part of it waits for the next day's prices
                known = [w for w in plan["windows"] if w[0] < plan["wait_from"]]
                self._send(self._t("plan_wait", deadline=evn.clock(plan["deadline"], tz, now_epoch, lg), kwh=f"{need:g}",
                                   now=f"{max(plan['grid_kwh'] - plan['wait_kwh'], 0.0):g}",
                                   windows=evn.windows_text(known, tz, now_epoch, lg), wait=f"{plan['wait_kwh']:g}",
                                   ref=evn.price_text(plan["price_ref"], lg),
                                   start=evn.clock(plan["wait_from"], tz, now_epoch, lg)))
            else:
                self._send(self._t("plan_deadline", deadline=evn.clock(plan["deadline"], tz, now_epoch, lg), kwh=f"{need:g}",
                                   solar=f"{plan['solar_kwh']:g}", grid=f"{plan['grid_kwh']:g}", windows=windows,
                                   amps=plan["current_a"], end=evn.clock(plan["end"], tz, now_epoch, lg)))

    # -- the morning question ---------------------------------------------------------------
    def _victron_morning(self, sessions: list[dict[str, Any]], now: datetime, now_epoch: int) -> None:
        tz = self.ctx["tz"]
        local = now.astimezone(tz)
        self.morning = {k: v for k, v in self.morning.items() if int(v.get("start", 0)) + ev.START_GRACE > now_epoch}
        today = local.date().isoformat()
        if not self.ctx.get("notify") or local.hour < MORNING_HOUR or self.morning_day == today:
            return
        self.morning_day = today
        flow_sid = (self.flow or {}).get("sid")
        lg = self.ctx["language"]
        for s in sessions:
            start = int(s["start"])
            if s.get("running") or s.get("completed") or s["id"] == flow_sid or not s.get("enabled", True) or start <= now_epoch:
                continue
            if datetime.fromtimestamp(start, tz).date() != local.date():
                continue
            token = _token()
            proposed = bool(s.get("proposed"))
            self.morning[s["id"]] = {"token": token, "step": "confirm", "start": start, "proposed": proposed}
            when = evn.clock(start, tz, now_epoch, lg)
            entry = self.ctx["entry_id"]
            self._send(self._t("morning_proposal" if proposed else "morning", time=when, kwh=f"{float(s.get('kwh') or 0):g}"), evn.buttons(entry, token, [
                (f"m_yes={s['id']}", self._t("yes")), (f"m_no={s['id']}", self._t("no")),
            ]), sid=s["id"])

    def _answer_morning(self, token: str, what: str, reply_text: Optional[str], now_epoch: int) -> bool:
        key, _, sid = what.partition("=")
        ask = self.morning.get(sid)
        if not ask or ask.get("token") != token:
            return False
        tz, lg, entry = self.ctx["tz"], self.ctx["language"], self.ctx["entry_id"]
        when = evn.clock(ask["start"], tz, now_epoch, lg)
        session = next((s for s in self.last_sessions if s["id"] == sid), None)  # type: ignore[attr-defined]
        car = self._car((session or {}).get("car"))
        if key == "m_no":
            # switched off, not removed (as of 2026.10.37): it stays on the
            # card with its tick off, so it can be switched on again
            # (as of 2026.12.24.11) a proposal is declined, unless it was taken over since
            declined = bool((session or {}).get("proposed"))
            try:
                self.save(sid, {"declined": True} if declined else {"enabled": False}, now_epoch)  # type: ignore[attr-defined]
            except (KeyError, ValueError):
                return False
            self.morning.pop(sid, None)
            self._send(self._t("morning_declined" if declined else "morning_removed", time=when), sid=sid)
            return True
        if key == "m_yes":
            if (session or {}).get("proposed"):
                # yes takes the proposal over, also when the next question stays open
                self.save(sid, {"enabled": True}, now_epoch)  # type: ignore[attr-defined]
            ask["step"] = "value"
            use_soc = bool(car and car.get("capacity_kwh"))
            ask["soc"] = use_soc
            self._send(self._t("morning_soc" if use_soc else "morning_kwh", time=when),
                       evn.reply(entry, token, f"m_val={sid}", lg, "ph_soc" if use_soc else "ph_kwh"), sid=sid)
            return True
        if key == "m_val":
            if ask.get("soc"):
                soc = evc.parse_soc(reply_text)
                kwh = evc.needed_kwh(car, soc) if soc is not None else None
                fields: dict[str, Any] = {"start_soc": soc}
            else:
                kwh = evc.parse_kwh(reply_text)
                fields = {"kwh": kwh}
            if kwh is None:
                self._send(self._t("bad") + self._t("morning_soc" if ask.get("soc") else "morning_kwh", time=when),
                           evn.reply(entry, token, f"m_val={sid}", lg, "ph_soc" if ask.get("soc") else "ph_kwh"), sid=sid)
                return False
            if car is not None and session is not None and not session.get("car"):
                fields["car"] = car["id"]
            try:
                self.save(sid, fields, now_epoch)  # type: ignore[attr-defined]
            except KeyError:
                return False
            self.morning.pop(sid, None)
            self._send(self._t("morning_set", time=when, kwh=f"{kwh:g}"), sid=sid)
            return True
        return False


class EvRuntime(_VictronMixin):
    """Stored state: `overrides` (predicted id -> your answer: `accepted` or
    `declined`, the prediction then as `base`, and edited fields), `manual`
    (sessions added on the card, or a charge that matched no session),
    `running` ({id, energy_start, low_since}) and `done` (id -> epoch).
    `history` is the car's hourly energy (and solar surplus) from the
    statistics, refreshed with the usage forecast; not stored."""

    def __init__(self) -> None:
        self.overrides: dict[str, dict[str, Any]] = {}
        self.manual: list[dict[str, Any]] = []
        self.running: Optional[dict[str, Any]] = None
        self.done: dict[str, int] = {}
        self.history: Optional[tuple[dict[int, float], Optional[dict[int, float]]]] = None
        self.last_sessions: list[dict[str, Any]] = []
        self.predicted: dict[str, dict[str, Any]] = {}   # this cycle's predictions, not stored
        # the Victron charger (as of 2026.10.27): the plugged-in car's
        # conversation and plan, the morning questions, and the
        # notifications to send this cycle (not stored)
        self.flow: Optional[dict[str, Any]] = None
        self.morning_day: Optional[str] = None
        self.morning: dict[str, dict[str, Any]] = {}
        self.outbox: list[dict[str, Any]] = []
        self.ctx: dict[str, Any] = {}
        # the plug-in log (as of 2026.10.29): [{car, on, off, kwh, choice,
        # deadline, soc}], LOG_DAYS long; log_since = when it started
        self.log: list[dict[str, Any]] = []
        self.log_since: Optional[int] = None
        self.rest_charger = False
        # the state-of-charge correction (as of 2026.10.35): [{car, at, soc,
        # target, planned, actual, ratio, how, used, why}], see ev.soc_factor
        self.soc_samples: list[dict[str, Any]] = []
        # finished sessions shown as "completed" (as of 2026.10.37): {id: {at, kwh}}
        self.finished: dict[str, dict[str, Any]] = {}
        # what the car took per quarter of an hour (as of 2026.12.22), for the diagnostics
        self.speed_log: list[dict[str, Any]] = []

    # -- store ---------------------------------------------------------------
    def restore(self, data: Optional[dict[str, Any]]) -> None:
        data = data or {}
        self.overrides = dict(data.get("overrides") or {})
        self.manual = list(data.get("manual") or [])
        self.running = data.get("running") or None
        self.done = {k: int(v) for k, v in (data.get("done") or {}).items()}
        self.flow = data.get("flow") or None
        self.morning_day = data.get("morning_day")
        self.morning = dict(data.get("morning") or {})
        self.log = list(data.get("log") or [])
        self.log_since = data.get("log_since")
        self.rest_charger = bool(data.get("rest_charger"))
        self.soc_samples = list(data.get("soc_samples") or [])
        self.finished = dict(data.get("finished") or {})
        self.speed_log = list(data.get("speed_log") or [])

    def as_store(self) -> dict[str, Any]:
        return {
            "overrides": self.overrides, "manual": self.manual, "running": self.running, "done": self.done,
            "flow": self.flow, "morning_day": self.morning_day, "morning": self.morning,
            "log": self.log, "log_since": self.log_since, "rest_charger": self.rest_charger,
            "soc_samples": self.soc_samples, "finished": self.finished,
            "speed_log": self.speed_log,
        }

    # -- card edits ----------------------------------------------------------
    def save(self, session_id: Optional[str], fields: dict[str, Any], now_epoch: int) -> str:
        """Create (no id) or change a session; returns its id. A running
        session keeps its day and start time. Any change to a proposal takes
        it over, `declined` makes it go away (as of 2026.12.24.11)."""
        edit = _clean_edit(fields)
        if fields.get("declined"):
            if not session_id or not session_id.startswith("h:"):
                raise ValueError("only a predicted session can be declined")
            if self.running and session_id == self.running.get("id"):
                raise ValueError("this session is charging now")
            self.overrides[session_id] = {"declined": True, **self._base(session_id)}
            return session_id
        if self.running and session_id == self.running.get("id"):
            edit.pop("start", None)
        if not session_id:
            if edit.get("start") is None:
                raise ValueError("a new session needs a start")
            session_id = "m:" + uuid.uuid4().hex[:10]
            self.manual.append(
                {
                    "id": session_id,
                    "start": edit["start"],
                    "kwh": edit.get("kwh", 10.0),
                    "mode": edit.get("mode", ev.MODE_FIXED),
                    "current_a": edit.get("current_a"),
                    "car": edit.get("car"),
                    "start_soc": edit.get("start_soc"),
                    "target_soc": edit.get("target_soc"),
                    "enabled": edit.get("enabled", True),
                    "deadline": edit.get("deadline"),
                }
            )
            return session_id
        if session_id.startswith("h:"):
            before = self.overrides.get(session_id)
            if before is None or before.get("declined"):
                before = {"accepted": True, **self._base(session_id)}
            self.overrides[session_id] = {**before, **edit}
            return session_id
        for s in self.manual:
            if s["id"] == session_id:
                s.update(edit)
                return session_id
        raise KeyError(session_id)

    def _base(self, session_id: str) -> dict[str, Any]:
        """The prediction as it is now, kept with your answer to it."""
        found = self.predicted.get(session_id)
        return {"base": {k: v for k, v in found.items() if k not in ("id", "label")}} if found else {}

    def remove(self, session_id: str) -> None:
        """A manual session is deleted; a predicted one is a proposal again
        (your answer and edit are dropped)."""
        if session_id.startswith("h:"):
            before = self.overrides.pop(session_id, None)
            if before and before.get("base") and session_id == (self.running or {}).get("id"):
                # charging: only the edit goes
                self.overrides[session_id] = {"accepted": True, "base": before["base"]}
            return
        if self.flow and self.flow.get("sid") == session_id:
            # (as of 2026.10.28) it comes back as long as the car is plugged in
            raise ValueError("This is the plugged-in car's session - unplug the car to end it, or change its plan")
        before = len(self.manual)
        self.manual = [s for s in self.manual if s["id"] != session_id]
        if len(self.manual) == before:
            raise KeyError(session_id)
        if self.running and self.running.get("id") == session_id:
            self.running = None

    # -- every cycle ---------------------------------------------------------
    def _keep_from(self) -> Optional[int]:
        """While a car is plugged in (as of 2026.10.36): the hour it was
        plugged in - sessions you added from then on wait for it (they stay
        past their start, and count only after it, see update)."""
        flow = self.flow
        if not flow or flow.get("since") is None:
            return None
        return _floor_hour(int(flow["since"]))

    def _prune(self, now_epoch: int) -> None:
        self.done = {k: v for k, v in self.done.items() if now_epoch - v < KEEP}
        self.finished = {k: v for k, v in self.finished.items() if now_epoch < int(v.get("at", 0)) + ev.FINISHED_SHOW}
        running_id = (self.running or {}).get("id")
        keep_from = self._keep_from()
        self.manual = [
            s for s in self.manual
            if s["id"] == running_id or s["id"] in self.done or int(s["start"]) + ev.START_GRACE > now_epoch
            or (keep_from is not None and int(s["start"]) >= keep_from)
        ]
        keep = {}
        for sid, o in self.overrides.items():
            start = o.get("start") or (o.get("base") or {}).get("start")
            if start is None:
                try:
                    start = int(datetime.strptime(sid[2:], "%Y-%m-%dT%H").timestamp())
                except ValueError:
                    continue
            if sid == running_id or now_epoch - int(start) < KEEP:
                keep[sid] = o
        self.overrides = keep

    def _track_running(
        self,
        sessions: list[dict[str, Any]],
        power_w: Optional[float],
        energy_kwh: Optional[float],
        now_epoch: int,
        phases: int,
        min_a: float,
        max_a: float,
        typical_kwh: float,
    ) -> bool:
        """Follow the charger. Returns True when the session list changed
        (a session started without a match, or one finished)."""
        charging = power_w is not None and power_w > RUNNING_W
        if self.running:
            if charging:
                self.running["low_since"] = None
                if self.running.get("energy_start") is None and energy_kwh is not None:
                    self.running["energy_start"] = energy_kwh
                return False
            if power_w is None:
                return False  # unknown: keep it as it is
            if self.running.get("low_since") is None:
                self.running["low_since"] = now_epoch
                return False
            if now_epoch - int(self.running["low_since"]) >= STOP_AFTER:
                self.done[self.running["id"]] = now_epoch
                # stays on the card as "completed" for 6 hours after the
                # charging stopped (as of 2026.10.37)
                start = self.running.get("energy_start")
                kwh_in = round(max(float(energy_kwh) - float(start), 0.0), 2) if start is not None and energy_kwh is not None else 0.0
                self.finished[self.running["id"]] = {"at": int(self.running["low_since"]), "kwh": kwh_in}
                self.running = None
                return True
            return False
        if not charging:
            return False
        # the session this charge belongs to: started around its start
        match = None
        # (as of 2026.12.24.11) sessions in the planning go before open proposals
        for s in sorted(sessions, key=lambda x: bool(x.get("proposed"))):
            if s["id"] in self.done:
                continue
            if int(s["start"]) - EARLY <= now_epoch < int(s["start"]) + ev.START_GRACE:
                if s.get("proposed") and match is not None and not match.get("proposed"):
                    break
                if match is None or abs(int(s["start"]) - now_epoch) < abs(int(match["start"]) - now_epoch):
                    match = s
        hour = _floor_hour(now_epoch)
        if match is None:
            sid = "m:" + uuid.uuid4().hex[:10]
            self.manual.append(
                {
                    "id": sid,
                    "start": hour,
                    "kwh": round(typical_kwh, 2),
                    "mode": ev.MODE_FIXED,
                    "current_a": ev.current_for_power((power_w or 0.0) / 1000.0, phases, min_a, max_a),
                    "car": None,
                    "start_soc": None,
                    "target_soc": None,
                    "enabled": True,
                    "auto": True,
                }
            )
            self.running = {"id": sid, "energy_start": energy_kwh, "low_since": None}
            return True
        if int(match["start"]) > now_epoch:
            # started early: the session starts now
            self.save(match["id"], {"start": hour}, now_epoch)
        elif match.get("proposed"):
            self.save(match["id"], {"enabled": True}, now_epoch)
        self.running = {"id": match["id"], "energy_start": energy_kwh, "low_since": None}
        return True

    def update(
        self,
        conf: dict[str, Any],
        now: datetime,
        tz: tzinfo,
        lookback_weeks: int,
        house_net: list[float],
        power_w: Optional[float],
        energy_kwh: Optional[float],
        days: int = 5,
        victron: Optional[dict[str, Any]] = None,
        notify: Optional[dict[str, Any]] = None,
    ) -> tuple[list[float], dict[str, Any]]:
        """This cycle's EV forecast per hour (hour 0 = the current hour, a
        full-hour value) and the Status sensor's `ev` attribute.
        `conf` holds the EV settings: phases, min_current, max_current,
        predict, cars. `victron` (a Victron EV charging station, as of
        2026.10.27): {connected, status, entry_id, language, notify,
        prices, price_start} - plugging in starts a session and the
        questions on the phone (`outbox`), see _VictronMixin; the
        attribute's `grid_120h` is the car's energy in its grid windows
        (the house battery stays out of it). `notify` (without the Victron
        charger, as of 2026.10.37): {entry_id, language, notify,
        notify_services} - for the 09:00 question about today's sessions."""
        phases = int(conf.get("phases") or 3)
        min_a = float(conf.get("min_current") or 6)
        max_a = float(conf.get("max_current") or 16)
        if max_a < min_a:
            max_a = min_a
        # each car with its state-of-charge correction (as of 2026.10.35)
        cars = []
        for c in conf.get("cars") or []:
            factor, used = ev.soc_factor(self.soc_samples, c.get("id"), ev.car_efficiency(c))
            cars.append({**c, "kwh_factor": factor, "kwh_factor_sessions": used})
        predict = bool(conf.get("predict", True))
        now_epoch = int(now.timestamp())
        hour0 = _floor_hour(now_epoch)
        hours = len(house_net)
        today = now.astimezone(tz).date()
        midnights = [datetime.combine(today + timedelta(days=i), time(0), tzinfo=tz) for i in range(days)]
        end_epoch = int(datetime.combine(today + timedelta(days=days), time(0), tzinfo=tz).timestamp())

        self._prune(now_epoch)
        predicted: list[dict[str, Any]] = []
        if victron is not None and self.log_since is None:
            self.log_since = now_epoch
        from_log = victron is not None and self.log_since is not None and now_epoch - int(self.log_since) >= lookback_weeks * 7 * 86400
        if predict and from_log:
            # (as of 2026.10.29) per connection, from the plug-in log
            predicted = ev.detect_connections(self.log, midnights, lookback_weeks, phases, min_a, max_a, tz)
        elif predict and self.history and victron is None:
            # (as of 2026.11.48) only without a charger of its own: with one the
            # charging hours are the ones the planning chose ("full by"), not
            # when the car is there - it waits for the plug-in log instead
            predicted = ev.detect_sessions(
                self.history[0], self.history[1], midnights, lookback_weeks, phases, min_a, max_a, tz
            )
        by_pred = self.predicted = {p["id"]: p for p in predicted}
        typical = sorted(p["kwh"] for p in predicted)
        typical_kwh = typical[len(typical) // 2] if typical else round(ev.power_kw(max_a, phases) * 2, 1)

        def build() -> list[dict[str, Any]]:
            return ev.build_sessions(
                predicted, self.overrides, self.manual, cars, now_epoch, end_epoch,
                running_id=(self.running or {}).get("id"), done=set(self.done),
                keep_from=self._keep_from() if victron is not None else None,
                finished=self.finished,
            )

        self.outbox = []
        if victron is not None:
            self.ctx = {**victron, "tz": tz, "cars": cars, "min_a": min_a, "max_a": max_a, "phases": phases, "now": now_epoch}
        elif notify is not None:
            # without the Victron charger only the morning question (as of 2026.10.37)
            self.ctx = {**notify, "tz": tz, "cars": cars, "min_a": min_a, "max_a": max_a, "phases": phases, "now": now_epoch}
        sessions = build()
        if victron is not None:
            changed = self._victron_track(
                sessions, bool(victron.get("connected")), victron.get("status"), energy_kwh, now_epoch, typical_kwh
            )
        else:
            changed = self._track_running(sessions, power_w, energy_kwh, now_epoch, phases, min_a, max_a, typical_kwh)
        if changed:
            sessions = build()
        if victron is not None:
            self._victron_plan(now_epoch, hour0, house_net, phases, min_a, max_a)
            self._victron_morning(sessions, now, now_epoch)
        elif notify is not None:
            self._victron_morning(sessions, now, now_epoch)

        delivered: dict[str, float] = {}
        if self.running and energy_kwh is not None and self.running.get("energy_start") is not None:
            delivered[self.running["id"]] = max(energy_kwh - float(self.running["energy_start"]), 0.0)

        # sessions in start order share the solar surplus: what one takes,
        # the next can't
        total = [0.0] * hours
        grid_total = [0.0] * hours
        net_left = list(house_net)
        out: list[dict[str, Any]] = []
        flow = self.flow if victron is not None else None
        # While a car is plugged in (as of 2026.10.36) the other sessions that
        # start before it's done wait for it: they stay on the card, and count
        # only from its end on (one charger, one car at a time) - up to then a
        # session added for 12:00 while a car charged until 15:15 was counted
        # on top of it, and dropped at 14:00. Its session goes first.
        if flow:
            sessions = sorted(sessions, key=lambda x: (x["id"] != flow["sid"], x["start"]))
        flow_end: Optional[int] = None
        flow_seen = False
        for s in sessions:
            if s.get("completed"):
                # finished (as of 2026.10.37): on the card, nothing ahead
                out.append(s)
                continue
            waits = flow_seen and s["id"] != (flow or {}).get("sid") and (flow_end is None or int(s["start"]) < flow_end)
            if waits:
                original = s
                if flow_end is None:
                    # its end isn't known yet: not counted at all for now
                    part = [0.0] * hours
                    out.append({**s, "end": None, "charged_kwh": 0.0, "waits_until": None, "waits": True})
                    continue
                s = {**s, "start": flow_end}
            grid_part = [0.0] * hours
            if flow and s["id"] == flow["sid"] and (flow.get("plan") or flow.get("done")):
                part, grid_part, info = self._flow_profile(s, now_epoch, hour0, hours, net_left, phases, min_a, max_a, delivered)
            elif s.get("mode") == ev.MODE_DEADLINE and victron is not None and not s.get("running"):
                # a planned "full by" (as of 2026.10.29)
                plan_lo, plan_hi, sun, sun_lo = self._plan_range(min_a, max_a)
                part, grid_part, pinfo = evc.planned_full_by(
                    s, now_epoch, hour0, hours, net_left, self.ctx.get("prices") or [], int(self.ctx.get("price_start") or 0),
                    phases, plan_lo, plan_hi,
                    battery=self._battery(now_epoch, hour0, net_left, int(s.get("deadline") or 0)), sun=sun, sun_min_a=sun_lo,
                    price_ref=self.ctx.get("price_ref"), price_later=self.ctx.get("price_later"),
                )
                info = [{**s, "end": pinfo["end"], "charged_kwh": pinfo["kwh"], "warning": pinfo["warning"], "full_by": pinfo["plan"]}]
            else:
                part, info = ev.ev_forecast([s], now_epoch, hour0, hours, net_left, phases, min_a, max_a, tz, delivered,
                                          self._share() if flow and s["id"] == flow["sid"] else 1.0)
            if waits:
                # shown at its own start, with when it counts from
                info = [{**i, "start": original["start"], "waits_until": flow_end, "waits": True} for i in info]
            if flow and s["id"] == flow["sid"]:
                flow_seen = True
                flow_end = next((int(i["end"]) for i in info if i.get("end") is not None), None)
            if ev.counts(s):
                total = [round(a + b, 4) for a, b in zip(total, part)]
                net_left = [round(n - p, 4) for n, p in zip(net_left, part)]
                # (as of 2026.11.24) its grid part only when it counts: a switched-off "full by"
                # still took its grid windows off the house's usage (the house at 0 or below then)
                grid_total = [round(a + b, 4) for a, b in zip(grid_total, grid_part)]
            out.extend(info)
        out.sort(key=lambda x: x["start"])
        self.last_sessions = out

        car_names = {c.get("id"): c.get("name") for c in cars}

        def iso(epoch: Optional[int]) -> Optional[str]:
            return datetime.fromtimestamp(int(epoch), tz).isoformat() if epoch is not None else None

        attr_sessions = []
        for s in out:
            current = s.get("current_a") or max_a
            item = {
                "id": s["id"],
                "start": iso(s["start"]),
                "end": iso(s.get("end")),
                "kwh": s.get("kwh"),
                "charged_kwh": s.get("charged_kwh"),
                "delivered_kwh": round(delivered.get(s["id"], 0.0), 2) if s.get("running") else None,
                "mode": s.get("mode", ev.MODE_FIXED),
                "current_a": int(round(min(max(float(current), min_a), max_a))),
                "power_kw": ev.power_kw(min(max(float(current), min_a), max_a), phases),
                "car": s.get("car"),
                "car_name": car_names.get(s.get("car")),
                "start_soc": s.get("start_soc"),
                "target_soc": s.get("target_soc"),
                # in the planning; a proposal isn't until it's taken over (as of 2026.12.24.11)
                "enabled": ev.counts(s),
                "proposed": bool(s.get("proposed")),
                "label": s.get("label"),
                "solar_history": bool(s.get("solar_history")) and s.get("mode") == ev.MODE_SOLAR,
                # (as of 2026.10.29) "full by" and where a prediction comes from
                "deadline": iso(s.get("deadline")) if s.get("deadline") else None,
                "source": s.get("source"),
                # (as of 2026.11.48) from the plug-in log: plugging in from then on takes it over
                "plug_from": iso(s.get("plug_from")) if s.get("plug_from") else None,
                "full_by": (
                    {"current_a": s["full_by"].get("current_a"), "tight": bool(s["full_by"].get("tight")),
                     "windows": [[iso(a), iso(b)] for a, b in s["full_by"].get("windows") or []],
                     "battery_windows": [[iso(a), iso(b)] for a, b in s["full_by"].get("battery_windows") or []],
                     "estimate": bool(s["full_by"].get("estimate")),
                     # (as of 2026.11.5) for the charge plan in the card
                     "window_kwh": s["full_by"].get("window_kwh"),
                     "window_cost": s["full_by"].get("window_cost"),
                     "battery_window_kwh": s["full_by"].get("battery_window_kwh"),
                     "battery_window_cost": s["full_by"].get("battery_window_cost"),
                     "solar_kwh": s["full_by"].get("solar_kwh"),
                     "grid_kwh": s["full_by"].get("grid_kwh"),
                     "battery_kwh": s["full_by"].get("battery_kwh"),
                     "cost": s["full_by"].get("cost"),
                     "grid_kw": s["full_by"].get("grid_kw"),
                     "ready_by": iso(s["full_by"].get("ready_by")) if s["full_by"].get("ready_by") else None,
                     # (as of 2026.11.57) what waits for the next day's prices
                     "price_ref": s["full_by"].get("price_ref"),
                     "wait_kwh": s["full_by"].get("wait_kwh"),
                     "wait_from": iso(s["full_by"].get("wait_from")) if s["full_by"].get("wait_from") else None,
                     "end": iso(s.get("end")) if s.get("end") else None}
                    if s.get("full_by") else None
                ),
                "running": bool(s.get("running")),
                "warning": s.get("warning"),
                # (as of 2026.10.36) waits for the plugged-in car: counts from
                # waits_until on (None: its end isn't known yet)
                "waits": bool(s.get("waits")),
                # (as of 2026.10.37) finished: shown for 6 hours, charged_kwh = what went in
                "completed": bool(s.get("completed")),
                "waits_until": iso(s.get("waits_until")) if s.get("waits_until") else None,
            }
            original = by_pred.get(s["id"])
            if original is not None and s.get("label") == ev.LABEL_EDITED:
                car = next((c for c in cars if c.get("id") == s.get("car")), None)
                avg = ev.apply_car({**original, "car": s.get("car")}, car) if car else original
                item["history"] = {
                    "start": iso(original["start"]),
                    "kwh": avg.get("kwh"),
                    "start_soc": avg.get("start_soc"),
                    "mode": original.get("mode"),
                }
            attr_sessions.append(item)

        attribute = {
            "sessions": attr_sessions,
            "cars": [
                {
                    "id": c.get("id"),
                    "name": c.get("name"),
                    "capacity_kwh": c.get("capacity_kwh"),
                    "target_soc": c.get("target_soc"),
                    "kwh_factor": c.get("kwh_factor", 1.0),
                    "efficiency": round(ev.car_efficiency(c) * 100, 1),
                    "kwh_factor_sessions": c.get("kwh_factor_sessions", 0),
                }
                for c in cars
            ],
            # the last samples of the state-of-charge correction (as of 2026.10.35)
            "soc_samples": self.soc_samples[-10:],
            "phases": phases,
            "min_current": int(min_a),
            "max_current": int(max_a),
            "predict": predict,
            "days": days,
            "power_w": power_w,
            "total_kwh": round(sum(s["charged_kwh"] or 0.0 for s in out if ev.counts(s)), 2),
            "forecast_120h": total,
            "house_net_120h": list(house_net),
            "grid_120h": grid_total,
        }
        if victron is not None:
            attribute["charger"] = self._charger_attribute(victron, now_epoch, tz)
        return total, attribute

    def _flow_profile(
        self, s: dict[str, Any], now_epoch: int, hour0: int, hours: int, net: list[float],
        phases: int, min_a: float, max_a: float, delivered: dict[str, float],
    ) -> tuple[list[float], list[float], list[dict[str, Any]]]:
        """The plugged-in car's session with a deadline plan: the grid
        windows at the max power, the rest on the sun up to the deadline."""
        flow = self.flow or {}
        got = delivered.get(s["id"], 0.0)
        zero = [0.0] * hours
        if flow.get("done") or not flow.get("plan"):
            return zero, zero, [{**s, "end": now_epoch, "charged_kwh": round(got, 2), "warning": None}]
        plan = flow["plan"]
        p_grid = float(plan.get("grid_kw") or ev.power_kw(max_a, phases))
        left = self.need_left() or 0.0
        grid = evc.grid_profile(plan["windows"], hour0, hours, now_epoch, p_grid, min(plan["grid_kwh"], left))
        # (as of 2026.11.4) the dear quarters out of the house battery: usage
        # for the battery forecast, so the charge plan fills it up again
        batt = evc.grid_profile(plan.get("battery_windows") or [], hour0, hours, now_epoch, p_grid,
                                min(float(plan.get("battery_kwh") or 0.0), left))
        solar, _ = ev.session_profile(
            {"start": now_epoch, "kwh": plan["solar_kwh"], "mode": ev.MODE_SOLAR}, now_epoch, hour0, hours, net,
            phases, min_a, max_a, int(plan["deadline"]),
        )
        part = [round(a + b + c, 4) for a, b, c in zip(grid, batt, solar)]
        info = {
            **s, "end": plan["end"],
            "charged_kwh": round(got + plan["solar_kwh"] + plan["grid_kwh"] + float(plan.get("battery_kwh") or 0.0), 2),
            "warning": ev.WARNING_SHORT if plan["short_kwh"] > 0.05 else None,
        }
        return part, grid, [info]

    def as_diag(self) -> dict[str, Any]:
        """The charge for the diagnostics (as of 2026.12.22): what is asked, what
        the car takes, and the last connections with the time they had to be done."""
        flow = self.flow
        keys = ("sid", "since", "charging_seen", "choice", "day", "deadline", "soc", "target_soc", "need_kwh", "done",
                "applied", "share", "no_power", "slow", "slow_told", "adopted", "external")
        return {
            "charger": {k: self.ctx.get(k) for k in ("status", "status_since", "mode", "set_current", "charge_on", "power_w", "auto")},
            "session": {k: flow.get(k) for k in keys} if flow else None,
            "per_quarter": self.speed_log, "connections": self.log[-10:],
        }

    def _charger_attribute(self, victron: dict[str, Any], now_epoch: int, tz: tzinfo) -> dict[str, Any]:
        flow = self.flow
        def iso(epoch: Optional[int]) -> Optional[str]:
            return datetime.fromtimestamp(int(epoch), tz).isoformat() if epoch is not None else None
        out: dict[str, Any] = {
            # (as of 2026.11.21) which charger: victron (sets the current) or zappi (modes);
            # blocked = a zappi locked without "charge when locked"
            "type": victron.get("charger") or evc.CHARGER_VICTRON,
            "blocked": bool(victron.get("blocked")),
            "zappi_mode": victron.get("mode") if victron.get("charger") == evc.CHARGER_ZAPPI else None,
            "connected": bool(victron.get("connected")),
            "status": victron.get("status"),
            "notify": bool(victron.get("notify")),
            "session": None,
        }
        if flow:
            plan = flow.get("plan") or {}
            out["session"] = {
                "id": flow["sid"],
                "car": flow.get("car"),
                "question": flow.get("step"),
                "choice": flow.get("choice"),
                "external": bool(flow.get("external")),
                "day": flow.get("day"),
                "deadline": iso(plan.get("deadline") or flow.get("deadline")),
                "need_kwh": flow.get("need_kwh"),
                "left_kwh": round(self.need_left(), 2) if self.need_left() is not None else None,
                "soc": flow.get("soc"),
                "done": bool(flow.get("done")),
                # (as of 2026.11.21) the car stopped itself well short of the goal
                "stopped_early": flow.get("stopped_early"),
                "windows": [[iso(a), iso(b)] for a, b in flow.get("windows") or []],
                # (as of 2026.11.4) dear quarters out of the house battery
                "battery_windows": [[iso(a), iso(b)] for a, b in flow.get("battery_windows") or []],
                "battery_kwh": plan.get("battery_kwh"),
                "solar_kwh": plan.get("solar_kwh"),
                "grid_kwh": plan.get("grid_kwh"),
                "short_kwh": plan.get("short_kwh"),
                "end": iso(plan.get("end")),
                # (as of 2026.10.29) for the card
                "since": iso(flow.get("since")),
                "current_a": flow.get("current_a"),
                "target_soc": flow.get("target_soc"),
                "soc_now": self._soc_now(),
                "plan_current_a": plan.get("current_a"),
                # (as of 2026.11.7) the charge plan in the card: per window kWh and cost
                "window_kwh": plan.get("window_kwh"),
                "window_cost": plan.get("window_cost"),
                "battery_window_kwh": plan.get("battery_window_kwh"),
                "battery_window_cost": plan.get("battery_window_cost"),
                "cost": plan.get("cost"),
                "grid_kw": plan.get("grid_kw"),
                "ready_by": iso(plan.get("ready_by")),
                "tight": bool(plan.get("tight")),
                "reach_kwh": plan.get("reach_kwh"),
                # (as of 2026.12.22) the car takes clearly less than asked and isn't done in time
                "slow": flow.get("slow"),
                # (as of 2026.11.57) what waits for the next day's prices
                "price_ref": plan.get("price_ref"),
                "wait_kwh": plan.get("wait_kwh"),
                "wait_from": iso(plan.get("wait_from")) if plan.get("wait_from") else None,
            }
        return out

