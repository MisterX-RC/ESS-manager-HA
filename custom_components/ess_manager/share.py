"""Sharing the diagnostics with the maker (as of 2026.12.32) - off by default.

Switched on ("Share diagnostics"), this installation asks the maker's server to
take part. The maker compares the control code with the owner and approves;
only then the diagnostics are sent, once every night (as of 2026.12.33, before
in the afternoon) when yesterday has been worked out, each installation at its
own time - with what came in and went out per hour (energy_hours.py). The packet is share_packet.py's.

One way only: the server's answer is one word (`status`) out of a fixed list,
and nothing else in it is read. Runs next to the cycle, not in it, so a
diagnosis also arrives when the cycle itself fails.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from datetime import datetime, timedelta
from typing import Any, Callable, Optional

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.json import ExtendedJSONEncoder
from homeassistant.helpers.storage import Store
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util

from . import share_packet as packet
from .const import DOMAIN
from .energy_history import async_energy_history
from .energy_hours import FIELDS, async_energy_hours

_LOGGER = logging.getLogger(__name__)

URL = "https://ess.homesweethome.top/in/v1"
SERVER_KEY = "wD4syEr0el5v6fnOuwopATZRMePJUcsCicsIEQSwJlQ="      # the public half
TICK = timedelta(minutes=5)
TIMEOUT = 60
FIRST_MINUTE, SPREAD_MINUTES = 30, 270                   # sent between 00:30 and 05:00
RETRY_S = (900, 1800, 3600, 7200, 14400)
ASK_S, ASK_LATER_S = 300, 900                            # is it approved yet: the first hour, after that
ASK_ENDED_S = 6 * 3600                                   # refused or gone: the maker can still change that

ASKING = "asking"           # switched on, the request hasn't arrived yet
PENDING = "pending"         # waits for the maker's approval
APPROVED = "approved"
REFUSED = "refused"
GONE = "gone"               # the request expired, or the maker disconnected it
CLOCK, FAILED = "clock", "failed"
# what the server can say; anything else (a page of something in between) is a failure
ANSWERS = ("received", "approved", "pending", "refused", "unknown", "clock", "old", "invalid", "too_big", "later")


def _store(hass: HomeAssistant, entry_id: str) -> Store:
    # private: the key in it is what makes this installation this installation
    return Store(hass, 1, f"{DOMAIN}_{entry_id}_share", private=True)


class Share:
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass, self.entry = hass, entry
        self.store = _store(hass, entry.entry_id)
        self.on = False
        self.state: Optional[str] = None
        self.error: Optional[str] = None
        self.sent: Optional[float] = None       # the last diagnosis that arrived
        self.energy_to: Optional[float] = None  # the hours of energy_hours.py the server has
        self.code: Optional[str] = None
        self.listener: Optional[Callable[[], None]] = None
        self._key: Optional[str] = None
        self._system: Optional[str] = None
        self._seq = 0
        self._asked = 0.0
        self._stop_due = False                  # switched off, the server doesn't know yet
        self._tried: Optional[float] = None     # the diagnosis of this slot isn't tried again
        self._now = False                       # Share now was pressed, and it hasn't arrived yet
        self._next = 0.0
        self._failures = 0
        self._lock = asyncio.Lock()

    async def async_load(self) -> None:
        data = await self.store.async_load()
        if not isinstance(data, dict):
            return
        self._key = data.get("key")
        self.on, self.state, self.sent = bool(data.get("on")), data.get("state"), data.get("sent")
        self._seq, self._asked = int(data.get("seq") or 0), float(data.get("asked") or 0)
        self._stop_due, self.energy_to = bool(data.get("stop_due")), data.get("energy_to")
        if self._key:
            self._identify()

    async def _async_save(self) -> None:
        await self.store.async_save({
            "key": self._key, "on": self.on, "state": self.state, "sent": self.sent, "seq": self._seq,
            "asked": self._asked, "stop_due": self._stop_due, "energy_to": self.energy_to,
        })

    def _identify(self) -> None:
        key = packet.public_key(packet.load_key(self._key))
        self._system = packet.system_id(key)
        self.code = packet.control_code(key, base64.b64decode(SERVER_KEY))

    def as_dict(self) -> dict[str, Any]:
        """For the switch, the card and the diagnostics - never the key."""
        return {
            "state": self.state if self.on else None,
            "control_code": self.code if self.on and self.state in (ASKING, PENDING, APPROVED) else None,
            "last_sent": dt_util.utc_from_timestamp(self.sent).isoformat(timespec="seconds") if self.sent else None,
            "error": self.error if self.on else None,
        }

    @callback
    def _changed(self) -> None:
        if self.listener:
            self.listener()

    # -- the switch --
    async def async_set(self, on: bool) -> None:
        """At once, whatever the network does: the server hears it in the background."""
        if on == self.on:
            return
        if on and self._key is None:
            self._key = packet.new_key()
            self._identify()
        self._stop_due = not on and self.state == APPROVED
        self.on = on
        if on:
            self.sent = self.energy_to = None       # the first one goes as soon as it's approved, with a whole year
        self.state = ASKING if on else None
        self.error = None
        self._next, self._failures, self._tried, self._now = 0.0, 0, None, False
        await self._async_save()
        self._changed()
        self.start()

    async def async_send_now(self) -> bool:
        """The card's Share now: outside the nightly one, which goes too. False when it didn't arrive."""
        if not self.on or self.state != APPROVED:
            raise ValueError("Sharing the diagnostics isn't on, or not approved yet")
        self._now, self._next = True, 0.0
        await self.async_tick()
        return not self._now and self.error is None

    async def async_send_history(self) -> dict[str, Any]:
        """(2026.12.35, pre-release only) once, by hand: all hours of the Energy dashboard's meters. What was sent."""
        if not self.on or self.state != APPROVED:
            raise ValueError("Sharing the diagnostics isn't on, or not approved yet")
        done: dict[str, Any] = {"from": None, "to": None, "hours": 0, "days_with_costs": 0, "packets": 0}
        async with self._lock:
            was = (self.error, self._next, self._failures)
            try:
                async for part in async_energy_history(self.hass, {**self.entry.data, **self.entry.options}, time.time()):
                    answer = await self._async_send(packet.HISTORY, part)
                    if answer == "invalid":
                        raise ValueError("The server doesn't know this yet: update ESS-dashboard to 0.5.0 first")
                    if answer != "received":
                        raise RuntimeError(f"The server didn't take it ({answer or 'not reached'}) after {done['packets']} packets; try again, nothing counts double")
                    hours, n = part["energy"], max(len(part["energy"][f] or []) for f in (*FIELDS, "soc"))
                    done["from"] = done["from"] or dt_util.utc_from_timestamp(hours["start"]).isoformat()
                    done["to"] = dt_util.utc_from_timestamp(hours["start"] + n * 3600).isoformat()
                    done["hours"] += n
                    done["days_with_costs"] += len(part["costs"])
                    done["packets"] += 1
            finally:
                self.error, self._next, self._failures = was        # the nightly one is another matter
        return done

    @callback
    def start(self, _now: Optional[datetime] = None) -> None:
        if (self.on or self._stop_due) and not self._lock.locked():
            self.entry.async_create_background_task(self.hass, self.async_tick(), f"{DOMAIN}_share")

    # -- the work --
    def slot(self, now: datetime) -> float:
        """The last moment a diagnosis was due: once a day, each installation at its own time."""
        minutes = FIRST_MINUTE + int(self._system[:8], 16) % SPREAD_MINUTES
        local = dt_util.as_local(now)
        at = local.replace(hour=minutes // 60, minute=minutes % 60, second=0, microsecond=0)
        return (at if at <= local else at - timedelta(days=1)).timestamp()

    async def async_tick(self) -> None:
        async with self._lock:
            # switched while it was busy: what's needed now follows right away
            for _ in range(4):
                before = (self.on, self.state)
                try:
                    await self._async_step()
                except Exception as err:  # noqa: BLE001 - sharing never disturbs the planning
                    _LOGGER.warning("ESS Manager (%s): sharing the diagnostics failed: %s", self.entry.title, type(err).__name__)
                    _LOGGER.debug("Sharing failed", exc_info=True)
                    self._failed(FAILED)
                self._changed()
                if (self.on, self.state) == before:
                    return

    async def _async_step(self) -> None:
        now = time.time()
        if now < self._next:
            return
        if not self.on:
            if self._stop_due:
                answer = await self._async_send(packet.STOP, {"wipe": False})
                if answer is not None and not self.on:
                    self._stop_due = False
                    await self._async_save()
            return
        if self.state != APPROVED:
            answer = await self._async_ask()
            if answer == "unknown" and self.state == ASKING:
                integration = await async_get_integration(self.hass, DOMAIN)
                answer = await self._async_send(packet.ENROLL, {"name": self.entry.title, "version": str(integration.version)})
                if answer == PENDING:
                    self._asked = now
            elif answer == "unknown" and self.state == PENDING and now - self._asked < 3600:
                self.state, self._next = ASKING, now + ASK_LATER_S - 10     # it got lost on the way: ask again
                await self._async_save()
                return
            await self._async_answered(answer)
            if self.error is None and self.state == PENDING:
                self._next = now + (ASK_S if now - self._asked < 3600 else ASK_LATER_S) - 10
            elif self.error is None and self.state in (REFUSED, GONE):
                self._next = now + ASK_ENDED_S
        else:
            slot = self.slot(dt_util.utcnow())
            # (2026.12.33) shared before the hours went along: those follow at once
            if not self._now and ((self.sent or 0) >= slot and self.energy_to or self._tried == slot):
                return
            content, reaches = await self._async_diagnosis()
            answer = await self._async_send(packet.DIAGNOSIS, content)
            if answer in ("invalid", "too_big"):        # the same again wouldn't help; tomorrow's may
                self._tried, self.error, self._now = slot, FAILED, False
            else:
                if answer is not None:
                    self._now = False       # not arrived: it stays due, and is tried again
                if answer in ("received", "old"):
                    self.sent, self.energy_to = time.time(), reaches or self.energy_to
                    self._tried = slot      # also when the hours couldn't be read: they go along tomorrow
                await self._async_answered(answer)

    async def _async_answered(self, answer: Optional[str]) -> None:
        if not self.on or answer is None:       # switched off meanwhile, or the failure is already noted
            return
        state = {"unknown": GONE, "refused": REFUSED, "pending": PENDING, "approved": APPROVED}.get(answer)
        if state is None and answer not in ("received", "old"):
            self._failed(FAILED)
            return
        if state == APPROVED and self.state != APPROVED:
            self.energy_to = None           # maybe it was all deleted there
        self.state = state or self.state
        self.error, self._failures, self._next = None, 0, 0.0
        await self._async_save()

    def _failed(self, error: str) -> None:
        self.error = error
        self._next = time.time() + RETRY_S[min(self._failures, len(RETRY_S) - 1)] - 10
        self._failures += 1

    async def _async_diagnosis(self) -> tuple[dict[str, Any], Optional[int]]:
        """The same as the file from Download diagnostics, and the energy per hour; what those hours reach to."""
        from .diagnostics import _jsonable, async_get_config_entry_diagnostics

        # a copy, made here: the packing happens in another thread
        content = {"home_assistant": {"version": HA_VERSION},
                   "data": _jsonable(await async_get_config_entry_diagnostics(self.hass, self.entry))}
        try:
            hours, reaches = await async_energy_hours(self.hass, {**self.entry.data, **self.entry.options}, self.energy_to, time.time())
        except Exception as err:  # noqa: BLE001 - the diagnosis goes anyway, the hours along with the next one
            _LOGGER.warning("ESS Manager (%s): the energy per hour couldn't be read for sharing: %s", self.entry.title, type(err).__name__)
            _LOGGER.debug("Energy per hour failed", exc_info=True)
            return content, None
        if hours:
            content["energy"] = hours
        return content, reaches

    async def _async_send(self, kind: str, content: dict[str, Any]) -> Optional[str]:
        """The server's answer; None when it can't be reached or the answer isn't its own."""
        now = time.time()
        self._seq = seq = max(int(now * 1000), self._seq + 1)
        key = self._key

        def pack() -> bytes:
            return packet.seal(kind, seq, int(now), json.dumps(content, cls=ExtendedJSONEncoder, separators=(",", ":")).encode(),
                               packet.load_key(key), base64.b64decode(SERVER_KEY))

        await self._async_save()        # a number is never used twice, also not after a restart
        return await self._async_request("post", "/send", await self.hass.async_add_executor_job(pack))

    async def _async_ask(self) -> Optional[str]:
        return await self._async_request("get", f"/status/{self._system}")

    async def _async_request(self, method: str, path: str, data: Optional[bytes] = None) -> Optional[str]:
        headers = {"User-Agent": "ESS-Manager", "Content-Type": "application/octet-stream"}
        try:
            async with asyncio.timeout(TIMEOUT):
                async with async_get_clientsession(self.hass).request(
                        method, URL + path, data=data, headers=headers, allow_redirects=False) as response:
                    raw = await response.content.read(4096)
            answer = json.loads(raw)
            status = answer.get("status") if isinstance(answer, dict) else None
        except Exception as err:  # noqa: BLE001 - no network, no server, a page of something in between
            _LOGGER.debug("ESS Manager (%s): the server can't be reached: %s", self.entry.title, err)
            status = None
        if status == "clock":
            self._failed(CLOCK)
        elif status not in ANSWERS or status == "later":
            self._failed(FAILED)
        else:
            return status
        return None

    async def async_forget(self) -> None:
        """The installation is deleted: tell the server, once, and drop the key."""
        await self.async_load()
        if self._key and self.on and self.state == APPROVED:
            try:
                async with asyncio.timeout(10):
                    await self._async_send(packet.STOP, {"wipe": False})
            except TimeoutError:
                pass
        await self.store.async_remove()
