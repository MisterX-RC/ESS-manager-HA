"""A diagnosis that didn't arrive: nothing since the last one is thrown away (as of 2026.12.44)."""
from datetime import timedelta

import pytest
from homeassistant.util import dt as dt_util

from custom_components.ess_manager import follow as fo, share as sh
from custom_components.ess_manager.follow import Follow

from .conftest import base_states
from .test_share import _start, _switch, _tick, server  # noqa: F401 - the fixture

DAY = 86400


def _times(co):
    return [dt_util.parse_datetime(r["time"]).timestamp() for r in co.decision_history()]


async def _day(hass, co, freezer, n=1):
    """A cycle and a tick every 2 hours; what's decided differs every time."""
    for i in range(12 * n):
        freezer.tick(7200)
        base_states(hass, dt_util.now())
        await co.async_refresh()
        co._record_decision({"action": ("charge", "idle")[i % 2], "status": str(i)})
        await co.share.async_tick()
    await hass.async_block_till_done(wait_background_tasks=True)


async def _shared(hass, freezer, server):
    freezer.move_to("2026-12-01 09:00:00+01:00")
    entry, co = await _start(hass)
    await _switch(hass, True)
    server.state = "approved"
    await _tick(hass, co, freezer, 5)
    assert server.kinds()[-1] == "diagnosis"
    return entry, co


async def test_nothing_extra_while_they_arrive(hass, freezer, server):
    _, co = await _shared(hass, freezer, server)
    await _day(hass, co, freezer, 3)
    now = dt_util.now().timestamp()
    assert len([t for t in _times(co) if t <= now - DAY]) == 1          # the one that was going on
    assert co.price_days() == [] and server.got[-1][1]["data"]["coordinator"]["price_days"] == []


async def test_held_on_to_and_all_goes_along(hass, freezer, server):
    entry, co = await _shared(hass, freezer, server)
    await _day(hass, co, freezer)
    got, last = len(server.got), co.share.sent
    server.raw = "<html>down</html>"
    await _day(hass, co, freezer, 2)
    # over a restart too
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    co = hass.data["ess_manager"][entry.entry_id]["coordinator"]
    await _day(hass, co, freezer)
    assert len(server.got) == got and co.share.sent == last and co.share.error == "failed"
    times = _times(co)
    assert times[0] <= last and len([t for t in times if t > last]) >= 36
    first = dt_util.as_local(dt_util.utc_from_timestamp(last)).date()
    days = [dt_util.as_local(dt_util.utc_from_timestamp(d["start"])).date() for d in co.price_days()]
    assert days == [first + timedelta(days=i) for i in range(1, 1 + len(days))] and len(days) >= 2
    assert all(d["step"] * len(d["sell"]) == DAY and len(d["buy"]) == len(d["sell"]) for d in co.price_days())
    # back again: everything in one go
    server.raw = None
    await _tick(hass, co, freezer, 5 * 60)
    assert len(server.got) == got + 1
    sent = server.got[-1][1]["data"]
    assert len(sent["coordinator"]["price_days"]) >= 2
    assert dt_util.parse_datetime(sent["decisions_24h"][0]["time"]).timestamp() <= last
    # and it's a day again
    await co.async_refresh()
    now = dt_util.now().timestamp()
    assert len([t for t in _times(co) if t <= now - DAY]) <= 1 and co.price_days() == []


async def test_at_most_a_week(hass, freezer, server):
    _, co = await _shared(hass, freezer, server)
    server.raw = "x"
    await _day(hass, co, freezer, 10)
    now = dt_util.now().timestamp()
    assert len([t for t in _times(co) if t <= now - 7 * DAY]) == 1 and len(_times(co)) >= 84
    assert 6 <= len(co.price_days()) <= 8
    # switched off: a day
    await _switch(hass, False)
    await co.async_refresh()
    assert len([t for t in _times(co) if t <= now - DAY]) <= 1 and co.price_days() == []


async def test_what_to_keep(hass, server):
    _, co = await _start(hass)
    s, now = co.share, 1_800_000_000.0
    assert s.keep_from(now) == now - DAY                                 # off
    s.on, s.state = True, sh.APPROVED
    assert s.keep_from(now) == now - DAY                                 # none arrived yet
    for sent, want in ((now - 100, now - DAY), (now + 9e5, now - DAY), (now - 2 * DAY, now - 2 * DAY - 600), (now - 30 * DAY, now - 7 * DAY)):
        s.sent = sent
        assert s.keep_from(now) == want
    s.sent, s.state = now - 3 * DAY, sh.PENDING
    assert s.keep_from(now) == now - DAY
    s.state, s._too_big = sh.APPROVED, True                              # it would stay too big for ever
    assert s.keep_from(now) == now - DAY


async def test_too_big_goes_without(hass, freezer, server):
    _, co = await _shared(hass, freezer, server)
    server.raw = "x"
    await _day(hass, co, freezer, 3)
    server.raw = '{"status": "too_big"}'
    await _day(hass, co, freezer)
    now = dt_util.now().timestamp()
    assert co.share.keep_from(now) == now - DAY
    server.raw = None
    await _day(hass, co, freezer)
    assert co.share.error is None and not co.share._too_big


@pytest.mark.parametrize("keep,left", [(None, 1), (3 * DAY, 3), (0, 1)])
def test_the_plan_check(keep, left):
    f, now = Follow(), 1_800_000_000
    for d in (6.5, 2.5, 1.5, 0.5):
        at = int(now - d * DAY)
        f.runs.append({"action": "charge", "from": at - 900, "to": at, "soc0": 1, "soc1": 2})
        f.events.append({"what": "power", "action": "charge", "from": at - 900, "to": at, "seen": d < 1, "partial": False, "stopped": False})
        f.changes.append({"at": at, "side": "buy", "what": "moved"})
        f.samples.extend([at, "charge"] for _ in range(700))
    f.keep_from = None if keep is None else now - keep
    f.step(now, {"action": "idle", "soc": 50}, True)
    assert len(f.runs) == len(f.events) == len(f.changes) == left
    assert len(f.samples) == (2100 if left == 3 else fo.DAY_SAMPLES)
    # the card: a day, and an old one nobody has seen isn't a warning
    shown = f.attribute()
    assert [len(shown[k]) for k in ("runs", "events", "changes")] == [1, 1, 1] and shown["state"] == "ok"
