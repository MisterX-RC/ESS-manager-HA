"""Fetching the price forecast (as of 2026.12.16): the expected electricity
prices of jeroen.nl, only when chosen in Configure.

A public service without an account or key (JSON-RPC over HTTP). Nothing about
the installation is sent, only that it's ESS Manager, its version and the link
to the project (`agent`, as of 2026.12.21, asked for by jeroen.nl). When it's
fetched: price_schedule.py. The source must be named wherever its prices are
shown ("Bron: jeroen.nl" - the price card and the docs do).
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, Optional

# Where the prices come from (Configure, page 1; the setting is still called
# price_forecast, so installations from before 2026.12.20 keep their choice):
SOURCE_NONE = "none"             # the price sensor only
SOURCE_JEROEN = "jeroen"         # the price sensor; the forecast and a backup from here
SOURCE_MAIN = "jeroen_main"      # from here; a price sensor is an optional backup
NAME = "jeroen.nl"
URL = "https://jeroen.nl/mcp"
FAILED_NOTICE_SECONDS = 12 * 3600   # without usable data that long: a notice
TIMEOUT = 60              # in the background; an answer can take half a minute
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


def chosen(value: Optional[str], country: Optional[str]) -> str:
    """The price source in use. An installation that never chose one (from
    before 2026.12.16, or not configured since) keeps its price sensor and gets
    the forecast and the backup next to it - in the Netherlands, the only
    prices jeroen.nl has. A stored choice always counts, also "none"."""
    return value or (SOURCE_JEROEN if country == "NL" else SOURCE_NONE)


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


def agent(version: Any, link: Optional[str]) -> str:
    """Who asks: the same for every installation of a version."""
    return f"ESS-Manager/{version or 'unknown'}" + (f" (+{link})" if link else "")


async def fetch(session: Any, user_agent: str) -> dict[str, Any]:
    """The forecast table; raises (aiohttp.ClientError, TimeoutError,
    ValueError) when it can't be fetched."""
    async with asyncio.timeout(TIMEOUT):
        async with session.post(URL, json=PAYLOAD, headers={**HEADERS, "User-Agent": user_agent}) as response:
            response.raise_for_status()
            return parse(await response.text())
