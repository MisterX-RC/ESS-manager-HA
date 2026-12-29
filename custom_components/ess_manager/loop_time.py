"""How long ESS Manager keeps Home Assistant's main loop busy (as of
2026.12.24.2) - for the diagnostics.

A cycle's total duration (`cycle_timing`) is mostly waiting: for the database
and the worker threads, and meanwhile Home Assistant carries on. What does
hold it up are the stretches in between, that run on the main loop itself.
`LoopTime.run` awaits a coroutine and times exactly those.
"""
from __future__ import annotations

import time
from collections import deque
from collections.abc import Awaitable, Generator
from typing import Any, Callable, Optional


class _Timed:
    """Awaits a coroutine, and gives each stretch between two waits (s) to `note`."""

    def __init__(self, coro: Awaitable[Any], note: Callable[[float], None]) -> None:
        self._coro = coro
        self._note = note

    def __await__(self) -> Generator[Any, Any, Any]:
        inner = self._coro.__await__()
        value: Any = None
        error: Optional[BaseException] = None
        while True:
            started = time.perf_counter()
            try:
                waits_for = inner.send(value) if error is None else inner.throw(error)
            except StopIteration as done:
                return done.value
            finally:
                self._note(time.perf_counter() - started)
            value, error = None, None
            try:
                value = yield waits_for
            except BaseException as err:  # noqa: BLE001 - a cancel too: it's the coroutine's own to handle
                error = err


class LoopTime:
    """The main loop's time of the last `keep` runs, and the longest stretch
    in one go since the start."""

    def __init__(self, keep: int = 60) -> None:
        self._runs: deque[tuple[float, float]] = deque(maxlen=keep)     # total, longest stretch (ms)
        self._longest: Optional[tuple[float, float]] = None             # ms, epoch

    async def run(self, coro: Awaitable[Any]) -> Any:
        total = longest = 0.0

        def note(seconds: float) -> None:
            nonlocal total, longest
            total += seconds
            longest = max(longest, seconds)

        try:
            return await _Timed(coro, note)
        finally:
            self.add(total, longest)

    def add(self, total_s: float, longest_s: float) -> None:
        self._runs.append((total_s * 1000.0, longest_s * 1000.0))
        if self._longest is None or longest_s * 1000.0 > self._longest[0]:
            self._longest = (longest_s * 1000.0, time.time())

    def as_dict(self) -> Optional[dict[str, Any]]:
        if not self._runs:
            return None
        totals = [r[0] for r in self._runs]
        return {
            "last_ms": round(totals[-1], 2),
            "avg_ms": round(sum(totals) / len(totals), 2),
            "max_ms": round(max(totals), 2),
            "longest_block_ms": round(max(r[1] for r in self._runs), 2),
            "count": len(totals),
            "longest_block_since_start": {"ms": round(self._longest[0], 2), "at": round(self._longest[1])},
        }
