"""The time on the main loop (as of 2026.12.24.2) - loop_time.py and the diagnostics."""
import asyncio
import json
import time

import pytest

from custom_components.ess_manager.diagnostics import async_get_config_entry_diagnostics
from custom_components.ess_manager.loop_time import LoopTime

from .conftest import base_states
from .test_cycle import _entry


def _busy(seconds):
    until = time.perf_counter() + seconds
    while time.perf_counter() < until:
        pass


async def test_only_the_loops_own_time_counts():
    async def work():
        _busy(0.02)
        await asyncio.sleep(0.2)                                                # waiting isn't busy
        _busy(0.04)
        await asyncio.get_running_loop().run_in_executor(None, time.sleep, 0.2)   # nor is a worker thread
        return "done"

    lt = LoopTime()
    assert lt.as_dict() is None
    assert await lt.run(work()) == "done"
    d = lt.as_dict()
    assert 60 <= d["last_ms"] < 180 and 40 <= d["longest_block_ms"] < 120 and d["count"] == 1


async def test_errors_and_a_cancel_go_through():
    lt, seen = LoopTime(), []

    async def fails():
        await asyncio.sleep(0)
        raise ValueError("no")

    with pytest.raises(ValueError):
        await lt.run(fails())

    async def handles():
        try:
            await asyncio.wait_for(asyncio.sleep(5), 0.01)
        except TimeoutError:
            seen.append("timeout")
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            seen.append("cancelled")
            raise

    task = asyncio.create_task(lt.run(handles()))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert seen == ["timeout", "cancelled"] and lt.as_dict()["count"] == 2


async def test_the_longest_block_outlives_the_last_runs():
    lt = LoopTime(keep=2)
    for s in (0.5, 0.01, 0.02):
        lt.add(s, s)
    d = lt.as_dict()
    assert d["count"] == 2 and d["max_ms"] == 20 and d["longest_block_since_start"]["ms"] == 500


async def test_in_the_diagnostics(hass):
    from homeassistant.util import dt as dt_util

    base_states(hass, dt_util.now())
    entry, co = await _entry(hass)
    await co.async_refresh()
    await co.async_fast_control()                                               # nothing to follow: not timed
    got = (await async_get_config_entry_diagnostics(hass, entry))["coordinator"]
    lt = got["loop_timing"]
    json.dumps(lt)
    assert lt["cycle"]["count"] == got["cycle_timing"]["cycles"] >= 2 and lt["entities"]["count"] >= 2
    assert 0 < lt["cycle"]["last_ms"] <= got["cycle_timing"]["last_ms"] + 1
    assert lt["fast_loop"] is None
