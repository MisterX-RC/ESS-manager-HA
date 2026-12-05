"""Pure-Python household usage forecasting from raw energy statistics.

Derives the hourly household usage forecast from Home Assistant's own
long-term recorder statistics (fetched via statistics_source.py, which is
the only HA-dependent half of this feature) - either through the
energy-balance identity with the Energy dashboard's grid/solar/battery
statistics, or directly from consumption meters.

Ported from the original hand-written system's SQL sensor (a single query
against MySQL's `statistics`/`statistics_meta` tables - still in the git
history, v0.2.x releases), but reimplemented here
in plain Python against a pre-fetched dict of hourly cumulative sums rather
than a raw SQL query, for two reasons: it works against any recorder
backend (the original query used MySQL-specific syntax like
UNIX_TIMESTAMP()/CAST(...AS UNSIGNED), which isn't portable to SQLite or
Postgres installs), and it can be unit-tested here with zero Home Assistant
dependency, the same way the rest of this module's siblings are.

Methodology (unchanged from the original): for each forecast hour, look at
the same calendar hour/day-of-week 1..N weeks in the past, and average the
actual household consumption Home Assistant's own energy statistics show
for each of those historical hours. Consumption for one historical hour is
derived from the energy-balance identity:

    consumption = solar_generated + grid_imported + battery_discharged
                  - grid_exported - battery_charged

each term being a delta between that hour's start and end cumulative
statistics ("sum") values.

Deliberate improvement over the original: the original's SQL used
`COALESCE(cur.sum - prev.sum, 0)` for every term, meaning a week with
genuinely missing data (an entity that didn't exist yet, a recorder gap)
silently contributed a 0 to the average instead of being excluded from it -
quietly pulling the forecast down (flagged, but never fixed, in the
original project's notes). Here, a week is only used if every configured
term has real data for that hour; weeks with any missing term are skipped
entirely rather than treated as zero. An hour with no usable week at all
(a statistic younger than a week) falls back to the same clock hour of the
last 7 days (as of v0.3.5, compute_usage_forecast_detailed).
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional, Union

HOUR_SECONDS = 3600
WEEK_SECONDS = 7 * 24 * HOUR_SECONDS

# A battery energy term can be a single statistic id (the manual
# "calculated" config, which only ever had one charge/one discharge field),
# a list of them (the Energy-dashboard source, since HA's Energy dashboard
# lets you configure any number of batteries), or None/empty.
BatteryTerm = Union[None, str, list[str]]


def _as_list(term: BatteryTerm) -> list[str]:
    if not term:
        return []
    if isinstance(term, str):
        return [term]
    return [t for t in term if t]


def _hour_delta(
    hourly_sums: dict[str, dict[int, float]], entity_id: str, hour_start_epoch: int
) -> Optional[float]:
    """The change in a cumulative 'sum' statistic over one hour, or None if
    either endpoint is missing (entity didn't exist yet, a recorder gap,
    etc.) - callers treat None as "this week's sample is unusable", not 0.
    """
    series = hourly_sums.get(entity_id)
    if not series:
        return None
    cur = series.get(hour_start_epoch)
    prev = series.get(hour_start_epoch - HOUR_SECONDS)
    if cur is None or prev is None:
        return None
    return cur - prev


def _week_sample(
    hourly_sums: dict[str, dict[int, float]],
    import_entities: list[str],
    export_entities: list[str],
    solar_entities: list[str],
    battery_charge_entity: BatteryTerm,
    battery_discharge_entity: BatteryTerm,
    hour_start_epoch: int,
) -> Optional[float]:
    """One historical hour's household consumption via the energy-balance
    identity, or None if any configured term is missing data for that hour
    (the whole sample is dropped rather than letting a missing term
    silently default to 0 - see module docstring).
    """
    total = 0.0
    added = list(solar_entities) + list(import_entities) + _as_list(battery_discharge_entity)
    subtracted = list(export_entities) + _as_list(battery_charge_entity)
    for entity_id in added:
        delta = _hour_delta(hourly_sums, entity_id, hour_start_epoch)
        if delta is None:
            return None
        total += delta
    for entity_id in subtracted:
        delta = _hour_delta(hourly_sums, entity_id, hour_start_epoch)
        if delta is None:
            return None
        total -= delta
    return total


# How each forecast hour's value was found (as of v0.3.5) - see
# compute_usage_forecast_detailed.
HISTORY_WEEKLY = "weekly"
HISTORY_RECENT_DAYS = "recent_days"
HISTORY_NONE = "none"

# The Usage forecast history sensor's state, from worst to best.
HISTORY_STATUS_OK = "OK"
HISTORY_STATUS_SHORT = "Short history"
HISTORY_STATUS_NONE = "No history"

DAY_SECONDS = 24 * HOUR_SECONDS
RECENT_DAYS = 7


def summarize_usage_history(sources: list[str], lookback_weeks: int) -> dict[str, Any]:
    """Count how the forecast hours were filled in (one entry per hour in
    `sources`: HISTORY_WEEKLY / HISTORY_RECENT_DAYS / HISTORY_NONE) and
    give it a single status: OK when every hour has a same-weekday average,
    "Short history" when some hours use the recent-days fallback, "No
    history" when some hours have nothing at all (and count as 0 kWh)."""
    weekly = sum(1 for src in sources if src == HISTORY_WEEKLY)
    recent = sum(1 for src in sources if src == HISTORY_RECENT_DAYS)
    none = sum(1 for src in sources if src == HISTORY_NONE)
    if none:
        status = HISTORY_STATUS_NONE
    elif recent:
        status = HISTORY_STATUS_SHORT
    else:
        status = HISTORY_STATUS_OK
    return {
        "status": status,
        "forecast_hours": len(sources),
        "hours_weekday_average": weekly,
        "hours_recent_days": recent,
        "hours_without_history": none,
        "lookback_weeks": lookback_weeks,
    }


def compute_usage_forecast_detailed(
    hourly_sums: dict[str, dict[int, float]],
    import_entities: list[str],
    export_entities: list[str],
    solar_entities: list[str],
    battery_charge_entity: BatteryTerm,
    battery_discharge_entity: BatteryTerm,
    now: datetime,
    forecast_hours: int,
    lookback_weeks: int,
    subtract_entities: Optional[list[str]] = None,
    week_weights: Optional[list[float]] = None,
) -> tuple[list[float], list[str]]:
    """Build the h0..h(forecast_hours-1) usage forecast array, plus how
    each hour was found.

    `week_weights` (as of 2026.10.22): the weight of week 1..lookback_weeks
    in the same-weekday average (None = all equal) - the forecast check's
    "recent weeks weigh more" method (accuracy.py), used when its backtest
    showed it's clearly better.

    `subtract_entities` (as of 2026.10.11): energy statistics taken out of
    every historical hour - the electric car's charger, which enters the
    forecast through its own sessions instead (ev.py). A missing value
    there counts as 0 (a charger younger than the history), never drops the
    week; an hour never goes below 0. h0 is the current (floor-aligned) hour, matching
    forecasting.build_net_energy's expectations exactly.

    Normally: the same hour on the same weekday, 1..lookback_weeks back
    (HISTORY_WEEKLY). Fallback for an hour with no usable week at all (as
    of v0.3.5 - typically a statistic or sensor younger than a week, which
    before this made the whole forecast 0 kWh for up to a week): the same
    clock hour on each of the last 7 days that has data, weekday ignored
    (HISTORY_RECENT_DAYS). With not even that, 0.0 (HISTORY_NONE). Only
    complete hours count - the current hour never has a statistic yet.
    """
    base_hour = now.replace(minute=0, second=0, microsecond=0)
    base_epoch = int(base_hour.timestamp())
    recent_first = base_epoch - RECENT_DAYS * DAY_SECONDS
    recent_last = base_epoch - HOUR_SECONDS

    subtract = [e for e in (subtract_entities or []) if e]

    def sample(epoch: int) -> Optional[float]:
        value = _week_sample(
            hourly_sums,
            import_entities,
            export_entities,
            solar_entities,
            battery_charge_entity,
            battery_discharge_entity,
            epoch,
        )
        if value is None or not subtract:
            return value
        for entity_id in subtract:
            value -= max(_hour_delta(hourly_sums, entity_id, epoch) or 0.0, 0.0)
        return max(value, 0.0)

    result: list[float] = []
    sources: list[str] = []
    for h in range(forecast_hours):
        target_hour_epoch = base_epoch + h * HOUR_SECONDS
        weighted = [
            (value, week_weights[week - 1] if week_weights and week - 1 < len(week_weights) else 1.0)
            for week in range(1, lookback_weeks + 1)
            if (value := sample(target_hour_epoch - week * WEEK_SECONDS)) is not None
        ]
        samples = [value for value, _ in weighted]
        source = HISTORY_WEEKLY
        if weighted and week_weights:
            total_weight = sum(w for _, w in weighted)
            result.append(round(sum(v * w for v, w in weighted) / total_weight, 3) if total_weight else 0.0)
            sources.append(source)
            continue
        if not samples:
            source = HISTORY_RECENT_DAYS
            days_back = range(1, (h * HOUR_SECONDS) // DAY_SECONDS + RECENT_DAYS + 2)
            samples = [
                value
                for days in days_back
                if recent_first <= (epoch := target_hour_epoch - days * DAY_SECONDS) <= recent_last
                and (value := sample(epoch)) is not None
            ]
        if not samples:
            source = HISTORY_NONE
        result.append(round(sum(samples) / len(samples), 3) if samples else 0.0)
        sources.append(source)
    return result, sources


def measured_hours(
    hourly_sums: dict[str, dict[int, float]],
    import_entities: list[str],
    export_entities: list[str],
    solar_entities: list[str],
    battery_charge_entity: BatteryTerm,
    battery_discharge_entity: BatteryTerm,
    day_start: datetime,
    now: datetime,
) -> dict[str, Optional[list[Optional[float]]]]:
    """Today's measured hours (as of v0.5.1), for the battery card's
    "measured" half: household usage per complete hour since `day_start`
    (local midnight), via the same identity as the forecast, and - when
    solar statistics are configured - the solar production per hour (None
    otherwise; the caller falls back to the solar forecast). An hour with a
    missing statistic is None. The current hour never has a statistic yet,
    so the lists stop at the last complete hour.
    """
    start_epoch = int(day_start.timestamp())
    base_epoch = int(now.replace(minute=0, second=0, microsecond=0).timestamp())
    usage: list[Optional[float]] = []
    solar: list[Optional[float]] = []
    for epoch in range(start_epoch, base_epoch, HOUR_SECONDS):
        value = _week_sample(
            hourly_sums,
            import_entities,
            export_entities,
            solar_entities,
            battery_charge_entity,
            battery_discharge_entity,
            epoch,
        )
        usage.append(round(max(value, 0.0), 3) if value is not None else None)
        if solar_entities:
            deltas = [_hour_delta(hourly_sums, entity_id, epoch) for entity_id in solar_entities]
            solar.append(None if any(d is None for d in deltas) else round(max(sum(deltas), 0.0), 3))
    return {"usage": usage, "solar": solar if solar_entities else None}


def compute_usage_forecast(
    hourly_sums: dict[str, dict[int, float]],
    import_entities: list[str],
    export_entities: list[str],
    solar_entities: list[str],
    battery_charge_entity: BatteryTerm,
    battery_discharge_entity: BatteryTerm,
    now: datetime,
    forecast_hours: int,
    lookback_weeks: int,
) -> list[float]:
    """compute_usage_forecast_detailed without the per-hour sources."""
    return compute_usage_forecast_detailed(
        hourly_sums,
        import_entities,
        export_entities,
        solar_entities,
        battery_charge_entity,
        battery_discharge_entity,
        now,
        forecast_hours,
        lookback_weeks,
    )[0]


def compute_usage_forecast_from_consumption(
    hourly_sums: dict[str, dict[int, float]],
    consumption_entities: list[str],
    now: datetime,
    forecast_hours: int,
    lookback_weeks: int,
) -> list[float]:
    """Same historical-hour-averaging methodology as compute_usage_forecast,
    for a home that already has one or more direct "total energy consumed"
    sensors, instead of needing to derive consumption from the
    solar/import/export/battery energy-balance identity.

    There's nothing to balance here - a direct consumption meter already
    *is* the answer, so this is just compute_usage_forecast with every term
    except "import" zeroed out (grid_import_entities is really just "sum
    and average whatever cumulative energy sensor(s) these are", which is
    exactly what a direct consumption meter needs too). Kept as its own
    named function rather than relying on callers to know that trick, so a
    future change to the balance-identity math doesn't silently change this
    path too without a deliberate decision.

    This also sidesteps a real failure mode the balance identity is exposed
    to: if one of its four terms comes from a coarser/less-frequently
    updating sensor than the others (e.g. a grid meter that only reports in
    0.1 kWh steps a few times an hour, next to a battery shunt updating
    every couple of minutes), Home Assistant's hourly statistics can
    attribute a real, continuous energy flow entirely to whichever single
    hour the coarse sensor happened to tick over in - producing
    nonsensical per-hour swings (including impossible negative
    "consumption") even though the day's total works out fine. A direct
    consumption meter has only one term, so there's nothing for it to be
    inconsistent with.
    """
    return compute_usage_forecast(
        hourly_sums,
        import_entities=consumption_entities,
        export_entities=[],
        solar_entities=[],
        battery_charge_entity=None,
        battery_discharge_entity=None,
        now=now,
        forecast_hours=forecast_hours,
        lookback_weeks=lookback_weeks,
    )


def compute_usage_forecast_from_consumption_detailed(
    hourly_sums: dict[str, dict[int, float]],
    consumption_entities: list[str],
    now: datetime,
    forecast_hours: int,
    lookback_weeks: int,
    subtract_entities: Optional[list[str]] = None,
    week_weights: Optional[list[float]] = None,
) -> tuple[list[float], list[str]]:
    """compute_usage_forecast_from_consumption plus the per-hour sources
    (see compute_usage_forecast_detailed)."""
    return compute_usage_forecast_detailed(
        hourly_sums,
        import_entities=consumption_entities,
        export_entities=[],
        solar_entities=[],
        battery_charge_entity=None,
        battery_discharge_entity=None,
        now=now,
        forecast_hours=forecast_hours,
        lookback_weeks=lookback_weeks,
        subtract_entities=subtract_entities,
        week_weights=week_weights,
    )


def ev_hourly_history(
    hourly_sums: dict[str, dict[int, float]],
    ev_entities: list[str],
    house_terms: Optional[tuple],
    solar_entities: list[str],
    start_epoch: int,
    end_epoch: int,
) -> tuple[dict[int, float], Optional[dict[int, float]]]:
    """The electric car's energy per hour (hour start epoch -> kWh) from
    `start_epoch` up to `end_epoch`, and - when the house is derived from
    the energy balance with solar statistics (`house_terms` = import,
    export, solar, battery charge, battery discharge) - the solar surplus
    per hour: solar minus the house without the car (None otherwise). For
    ev.detect_sessions (as of 2026.10.11)."""
    ev: dict[int, float] = {}
    surplus: Optional[dict[int, float]] = {} if house_terms and solar_entities else None
    for epoch in range(start_epoch, end_epoch, HOUR_SECONDS):
        deltas = [_hour_delta(hourly_sums, e, epoch) for e in ev_entities]
        if any(d is None for d in deltas):
            continue
        car = max(sum(deltas), 0.0)
        ev[epoch] = round(car, 3)
        if surplus is not None:
            house = _week_sample(hourly_sums, *house_terms, epoch)
            solar = [_hour_delta(hourly_sums, e, epoch) for e in solar_entities]
            if house is not None and not any(d is None for d in solar):
                surplus[epoch] = round(sum(solar) - max(house - car, 0.0), 3)
    return ev, surplus


def energy_prefs_to_sources(prefs: Optional[dict[str, Any]]) -> dict[str, list[str]]:
    """Map Home Assistant's Energy dashboard preferences (what
    `homeassistant.components.energy.data.async_get_manager(hass).data`
    holds) onto the five statistic-id lists compute_usage_forecast's
    energy-balance identity needs: grid import, grid export, solar
    production, battery charged, battery discharged.

    Kept pure (a plain dict in, plain lists out) so it can be unit-tested
    without Home Assistant - the only HA-dependent part is fetching the
    prefs dict itself (coordinator.py).

    Handles BOTH shapes HA has used for grid sources:
      - legacy: one "grid" entry with `flow_from: [{stat_energy_from}, ...]`
        and `flow_to: [{stat_energy_to}, ...]` arrays (one item per tariff/
        meter);
      - current: one "grid" entry per connection, carrying its own
        `stat_energy_from` (import) and optional `stat_energy_to` (export)
        directly.
    Solar: `stat_energy_from` = production. Battery: `stat_energy_from` =
    energy discharged OUT of the battery, `stat_energy_to` = energy charged
    INTO it (HA's naming is from the house's point of view). Gas/water and
    device-level consumption are ignored - they're not part of the
    electricity balance. Duplicates and blanks are dropped, order kept.
    These are statistic ids, not necessarily entity ids - an external
    statistic like "tibber:energy_consumption" is valid and is fetched the
    same way by statistics_source.py.
    """
    out: dict[str, list[str]] = {
        "import": [],
        "export": [],
        "solar": [],
        "battery_charge": [],
        "battery_discharge": [],
    }

    def add(key: str, value: Any) -> None:
        if isinstance(value, str) and value and value not in out[key]:
            out[key].append(value)

    for source in (prefs or {}).get("energy_sources") or []:
        if not isinstance(source, dict):
            continue
        kind = source.get("type")
        if kind == "grid":
            for flow in source.get("flow_from") or []:
                if isinstance(flow, dict):
                    add("import", flow.get("stat_energy_from"))
            for flow in source.get("flow_to") or []:
                if isinstance(flow, dict):
                    add("export", flow.get("stat_energy_to"))
            add("import", source.get("stat_energy_from"))
            add("export", source.get("stat_energy_to"))
        elif kind == "solar":
            add("solar", source.get("stat_energy_from"))
        elif kind == "battery":
            add("battery_discharge", source.get("stat_energy_from"))
            add("battery_charge", source.get("stat_energy_to"))
    return out


def usage_cache_is_stale(computed_at: Optional[datetime], now: datetime) -> bool:
    """Whether a cached usage forecast must be recomputed: once per hour,
    as soon as the current hour differs from the hour it was computed in.

    The forecast array is anchored to the hour it was computed in (h0 is
    *that* hour), so it's only valid within that same hour - reused after
    the hour changes, every value lands one hour early (a live dump at 19:04
    still showed the 18:00 value at h0, under the old 55-minute age limit).
    Within the hour nothing it depends on can change: it only looks at the
    same hour one or more weeks back, and hourly long-term statistics only
    land once an hour - so there's no reason to recompute more often, and
    recomputing right at the top of the hour is safe (it never needs the
    hour that just ended).
    """
    if computed_at is None:
        return True
    return now.replace(minute=0, second=0, microsecond=0) != computed_at.replace(minute=0, second=0, microsecond=0)


# The short-term correction (as of 2026.11.33): the usage
# forecast is a weekly pattern - an extra load that started a few days ago
# (or a house left empty) only shows in it after weeks. The last
# SHORT_HOURS complete hours, measured against what was forecast for them,
# give a difference per hour that's added to the coming hours, fading out
# over SHORT_FADE_HOURS: in full this hour, nothing from the 6th hour on.
# A difference, not a factor: an extra load that keeps running adds the
# same kWh to a quiet hour and to a peak (a factor of 2.6 would also make
# a 1 kWh evening peak 2.6 kWh). Only when it's clear: at least
# SHORT_MIN_KWH off over those hours together. Both ways.
SHORT_HOURS = 3
SHORT_FADE_HOURS = 6
SHORT_MIN_KWH = 0.3


def household_hour(
    hourly_sums: dict[str, dict[int, float]],
    terms: tuple,
    subtract: Optional[list[str]],
    epoch: int,
) -> Optional[float]:
    """One hour's household usage as the forecast counts it: the identity
    over `terms` (import, export, solar, battery charge, battery
    discharge), minus `subtract` (the car, the heat pump with its own
    meter). None when a term is missing."""
    value = _week_sample(hourly_sums, *terms, epoch)
    if value is None:
        return None
    for entity_id in [e for e in (subtract or []) if e]:
        value -= max(_hour_delta(hourly_sums, entity_id, epoch) or 0.0, 0.0)
    return round(max(value, 0.0), 3)


# the lowest a correction down takes an hour to (kWh, as of 2026.12.8): 75 W
SHORT_FLOOR_KWH = 0.075


def short_term_offset(measured: list[Optional[float]], forecast: list[Optional[float]]) -> Optional[float]:
    """The difference per hour (kWh, + = more used than forecast) over the
    last hours, 0.0 when it's too small to act on, None when an hour is
    missing (no correction)."""
    if len(measured) < SHORT_HOURS or len(forecast) < SHORT_HOURS:
        return None
    if any(v is None for v in measured) or any(v is None for v in forecast):
        return None
    diff = sum(measured) - sum(forecast)
    if abs(diff) < SHORT_MIN_KWH:
        return 0.0
    return round(diff / len(measured), 3)


def apply_short_term(usage: list[float], offset: Optional[float]) -> tuple[list[float], list[float]]:
    """The forecast with the difference added, fading out: hour 0 (this
    hour) in full, hour i by (SHORT_FADE_HOURS - i) / SHORT_FADE_HOURS.
    A correction down never takes an hour below SHORT_FLOOR_KWH (as of
    2026.12.8 - a house with Home Assistant and a battery system running
    never uses nothing; it used to stop at 0), nor below what the hour
    already had. Returns (the forecast, what was added per hour)."""
    if not offset:
        return list(usage), [0.0] * len(usage)
    out: list[float] = []
    added: list[float] = []
    for i, u in enumerate(usage):
        w = max(SHORT_FADE_HOURS - i, 0) / SHORT_FADE_HOURS
        new = round(max(u + offset * w, min(u, SHORT_FLOOR_KWH), 0.0), 3)
        out.append(new)
        added.append(round(new - u, 3))
    return out, added
