"""Fetching the price forecast (as of 2026.12.16): the expected electricity
prices of jeroen.nl, only when chosen in Configure.

A public service without an account or key (JSON-RPC over HTTP). Nothing about
the installation is sent. The source must be named wherever its prices are
shown ("Bron: jeroen.nl" - the price card and the docs do).
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

SOURCE_NONE = "none"
SOURCE_JEROEN = "jeroen"
NAME = "jeroen.nl"
URL = "https://jeroen.nl/mcp"
FETCH_SECONDS = 3600      # at most once an hour, also after a failure
TIMEOUT = 30
KEYS = ("columns", "rows", "forecast_made_at_utc")
HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json, text/event-stream",
    "MCP-Protocol-Version": "2025-06-18",
}
PAYLOAD = {
    "jsonrpc": "2.0", "id": 1, "method": "tools/call",
    "params": {"name": "get_electricity_price_forecast", "arguments": {"days": 7, "resolution": "quarter"}},
}


def parse(text: str) -> dict[str, Any]:
    """The table out of the answer; ValueError when it isn't one."""
    try:
        table = json.loads(text)["result"]["structuredContent"]
        out = {k: table[k] for k in KEYS}
    except (KeyError, TypeError, ValueError) as err:
        raise ValueError("no forecast in the answer") from err
    if not isinstance(out["columns"], list) or not isinstance(out["rows"], list) or not out["rows"]:
        raise ValueError("no forecast in the answer")
    return out


async def fetch(session: Any) -> dict[str, Any]:
    """The forecast table; raises (aiohttp.ClientError, TimeoutError,
    ValueError) when it can't be fetched."""
    async with asyncio.timeout(TIMEOUT):
        async with session.post(URL, json=PAYLOAD, headers=HEADERS) as response:
            response.raise_for_status()
            return parse(await response.text())
