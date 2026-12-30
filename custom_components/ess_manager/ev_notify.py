"""The phone notifications of the Victron EV charger (as of 2026.10.27) -
pure Python: the texts (English / Dutch, by Home Assistant's language) and
the payload for the Home Assistant Companion app's notify service, with
buttons or a reply field (actionable notifications). The answer comes back
as a `mobile_app_notification_action` event with the action id (and
`reply_text` for the reply field).

Action ids: "ESSEV:<entry id>:<token>:<what>" - the token is the
conversation's, so a tap on an old notification does nothing.
"""
from __future__ import annotations

import math
from datetime import datetime, tzinfo
from typing import Any, Optional

PREFIX = "ESSEV"
# Android shows at most three buttons; more cars than this are typed
MAX_BUTTONS = 3

TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "title": "Electric car",
        "connected": "{car} is plugged in. What should happen?",
        "connected_nocar": "A car is plugged in. What should happen?",
        "asap": "As fast as possible",
        "calm": "Slowly now",
        "deadline": "Full by a time",
        "which_car": "A car is plugged in. Which one?",
        "which_car_typed": "A car is plugged in. Which one? Type its number or name:\n{list}",
        "day": "Full by when?",
        "today": "Today",
        "tomorrow": "Tomorrow",
        "after": "The day after tomorrow",
        "any": "Doesn't matter",
        "hour": "At what time should it be full ({day})? E.g. 7 or 7:30",
        "hour_past": "That time has passed - at what time should it be full ({day})?",
        "soc": "What is the car's state of charge now (%)?",
        "kwh": "How much energy (kWh) should go in?",
        "bad": "Couldn't read that. ",
        "reply": "Answer",
        "send": "Send",
        "ph_soc": "e.g. 45",
        "ph_kwh": "e.g. 20",
        "ph_hour": "e.g. 7:00",
        "ph_car": "e.g. 1",
        "plan_asap": "Charging at full speed ({kw} kW): {kwh} kWh, full at about {end}.",
        "plan_calm": "Charging slowly ({kw} kW): {kwh} kWh, full at about {end}.",
        "plan_deadline": "Full by {deadline}: {kwh} kWh - {solar} kWh expected from the sun, {grid} kWh bought in the cheapest hours at {amps} A{windows}. Full at about {end} (an hour to spare).",
        "plan_tight": "Full by {deadline} doesn't fit, not even at full power: {kwh} kWh needed, {reach} kWh in by then{pct}. Charging at full power, full at about {end}.",
        # (as of 2026.12.22) the car takes clearly less than asked, also at a higher current
        "slow": "The car charges at {kw} kW instead of {asked} kW. Full by {deadline} doesn't fit like this: {reach} of the {kwh} kWh still needed is in by then, full at about {end}. Check the charge current set in the car, or unplug it and plug it in again.",
        "slow_none": "The car has taken no power for 15 minutes, while {kwh} kWh still has to go in for full by {deadline}. If it's at its own charge limit there's nothing to do; otherwise check the car, or unplug it and plug it in again.",
        "plan_solar": "Charging on the solar surplus only: {kwh} kWh as far as the sun allows.",
        "plan_short": "Full by {deadline} doesn't fit: {kwh} kWh needed, {short} kWh short. Charging as much as possible{windows}.",
        "plan_any": "Charging on the sun first, the rest in the cheapest hours known: {kwh} kWh{windows}, full at about {end}.",
        # (as of 2026.11.57) done after the known prices: part of it waits for the next day's prices
        "plan_wait": "Full by {deadline}: {kwh} kWh. The prices for then aren't known yet: {now} kWh now in quarters at or below the usual price of the last week ({ref}/kWh){windows}, {wait} kWh waits for the next day's prices (in at about 13:00) - without them it charges from {start}.",
        "plan_unknown_end": "not known yet",
        "windows": " ({list})",
        "morning": "A charging session is planned today at {time} ({kwh} kWh). Still right?",
        "morning_proposal": "A charging session is predicted today at {time} ({kwh} kWh). It isn't in the planning yet - take it over?",
        "morning_declined": "The predicted session at {time} is declined.",
        "adopted": "{car} is plugged in - the planned session is taken over: {plan}, {kwh} kWh. Is that right?",
        # (as of 2026.11.21) with a battery size: the state of charge now asked right away
        "adopted_soc": "{car} is plugged in - the planned session is taken over: {plan}, from {soc} % to {target} %. Is it at {soc} %? Tap Yes, or fill in its state of charge.",
        "adopted_soc_ask": "{car} is plugged in - the planned session is taken over: {plan}, to {target} %. What is its state of charge now?",
        "give_soc": "State of charge",
        "other": "Something else",
        "w_deadline": "full by {t}",
        "w_solar": "on the solar surplus",
        "w_calm": "slowly",
        "w_asap": "as fast as possible",
        "yes": "Yes",
        "no": "No",
        "morning_soc": "Charging at {time}: what will the car's state of charge be (%)?",
        "morning_kwh": "Charging at {time}: how much energy (kWh) should go in?",
        "morning_removed": "The session at {time} is switched off (it stays on the card).",
        "morning_set": "Session at {time}: {kwh} kWh.",
    },
    "nl": {
        "title": "Elektrische auto",
        "connected": "{car} is aangesloten. Wat moet er gebeuren?",
        "connected_nocar": "Er is een auto aangesloten. Wat moet er gebeuren?",
        "asap": "Zo snel mogelijk",
        "calm": "Nu rustig",
        "deadline": "Vol voor tijd X",
        "which_car": "Er is een auto aangesloten. Welke?",
        "which_car_typed": "Er is een auto aangesloten. Welke? Typ het nummer of de naam:\n{list}",
        "day": "Wanneer moet hij vol zijn?",
        "today": "Vandaag",
        "tomorrow": "Morgen",
        "after": "Overmorgen",
        "any": "Maakt niet uit",
        "hour": "Hoe laat moet hij vol zijn ({day})? Bijv. 7 of 7:30",
        "hour_past": "Die tijd is al voorbij - hoe laat moet hij vol zijn ({day})?",
        "soc": "Wat is de laadstand van de auto nu (%)?",
        "kwh": "Hoeveel energie (kWh) moet erin?",
        "bad": "Dat kon ik niet lezen. ",
        "reply": "Antwoord",
        "send": "Verstuur",
        "ph_soc": "bijv. 45",
        "ph_kwh": "bijv. 20",
        "ph_hour": "bijv. 7:00",
        "ph_car": "bijv. 1",
        "plan_asap": "Laden op vol vermogen ({kw} kW): {kwh} kWh, vol rond {end}.",
        "plan_calm": "Rustig laden ({kw} kW): {kwh} kWh, vol rond {end}.",
        "plan_deadline": "Vol om {deadline}: {kwh} kWh - {solar} kWh verwacht van de zon, {grid} kWh ingekocht in de goedkoopste uren op {amps} A{windows}. Vol rond {end} (een uur speling).",
        "plan_tight": "Vol om {deadline} lukt niet, ook niet op vol vermogen: {kwh} kWh nodig, {reach} kWh op tijd{pct}. Laden op vol vermogen, vol rond {end}.",
        "slow": "De auto laadt met {kw} kW in plaats van {asked} kW. Vol om {deadline} lukt zo niet: van de {kwh} kWh die er nog in moet is er dan {reach} in, vol rond {end}. Controleer de laadstroom in de auto, of haal de stekker eruit en sluit hem opnieuw aan.",
        "slow_none": "De auto neemt al 15 minuten geen stroom, terwijl er nog {kwh} kWh in moet voor vol om {deadline}. Zit hij aan zijn eigen laadlimiet, dan hoef je niets te doen. Controleer anders de auto, of haal de stekker eruit en sluit hem opnieuw aan.",
        "plan_solar": "Laden op zon-overschot: {kwh} kWh zover de zon het toelaat.",
        "plan_short": "Vol om {deadline} past niet: {kwh} kWh nodig, {short} kWh tekort. Laden zoveel als kan{windows}.",
        "plan_any": "Eerst op de zon, de rest in de goedkoopste bekende uren: {kwh} kWh{windows}, vol rond {end}.",
        "plan_wait": "Vol om {deadline}: {kwh} kWh. De prijzen voor dan zijn nog niet bekend: {now} kWh nu in kwartieren tot de gewone prijs van de afgelopen week ({ref}/kWh){windows}, {wait} kWh wacht op de prijzen van de volgende dag (rond 13:00) - komen die niet, dan laadt hij vanaf {start}.",
        "plan_unknown_end": "nog niet bekend",
        "windows": " ({list})",
        "morning": "Er staat vandaag om {time} een laadsessie gepland ({kwh} kWh). Klopt dat nog?",
        "morning_proposal": "Er wordt vandaag om {time} een laadsessie voorspeld ({kwh} kWh). Die telt nog niet mee - overnemen?",
        "morning_declined": "De voorspelde sessie van {time} is afgewezen.",
        "adopted": "{car} is aangesloten - de geplande sessie is overgenomen: {plan}, {kwh} kWh. Klopt dat?",
        "adopted_soc": "{car} is aangesloten - de geplande sessie is overgenomen: {plan}, van {soc} % naar {target} %. Staat hij op {soc} %? Tik op Ja, of vul de laadstand in.",
        "adopted_soc_ask": "{car} is aangesloten - de geplande sessie is overgenomen: {plan}, tot {target} %. Wat is de laadstand nu?",
        "give_soc": "Laadstand",
        "other": "Anders",
        "w_deadline": "vol om {t}",
        "w_solar": "op zon-overschot",
        "w_calm": "rustig",
        "w_asap": "zo snel mogelijk",
        "yes": "Ja",
        "no": "Nee",
        "morning_soc": "Laden om {time}: wat wordt de laadstand van de auto (%)?",
        "morning_kwh": "Laden om {time}: hoeveel energie (kWh) moet erin?",
        "morning_removed": "De sessie van {time} is uitgeschakeld (hij blijft op de kaart staan).",
        "morning_set": "Sessie van {time}: {kwh} kWh.",
    },
}


WEEKDAYS = {
    "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
    "nl": ["maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag"],
}


def day_name(language: str, offset: int, now_epoch: int, tz: tzinfo, button: bool = False) -> str:
    """Today as "today" / "vandaag", tomorrow and later as the day of the week
    ("Tuesday" / "dinsdag"; capitalised on a button) - as of 2026.10.31."""
    if offset == 0:
        word = t(language, "today")
        return word if button else word.lower()
    when = datetime.fromtimestamp(int(now_epoch), tz)
    word = WEEKDAYS[language][(when.weekday() + offset) % 7]
    return word[:1].upper() + word[1:] if button else word


def lang(language: Optional[str]) -> str:
    return "nl" if (language or "").lower().startswith("nl") else "en"


def t(language: str, key: str, **values: Any) -> str:
    return TEXTS[language][key].format(**values)


def action_id(entry_id: str, token: str, what: str) -> str:
    return f"{PREFIX}:{entry_id}:{token}:{what}"


def parse_action(action: Any) -> Optional[tuple[str, str, str]]:
    """(entry id, token, what) of one of our action ids, None otherwise."""
    if not isinstance(action, str) or not action.startswith(PREFIX + ":"):
        return None
    parts = action.split(":", 3)
    if len(parts) != 4:
        return None
    return parts[1], parts[2], parts[3]


def clock(epoch: Optional[int], tz: tzinfo, now_epoch: Optional[int] = None, language: str = "en") -> str:
    """"18:45", or with the day when it isn't today ("Tue 07:00" / "di 07:00")."""
    if epoch is None:
        return t(language, "plan_unknown_end")
    when = datetime.fromtimestamp(int(epoch), tz)
    if now_epoch is not None and when.date() != datetime.fromtimestamp(int(now_epoch), tz).date():
        days = {"en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"], "nl": ["ma", "di", "wo", "do", "vr", "za", "zo"]}
        return f"{days[language][when.weekday()]} {when:%H:%M}"
    return f"{when:%H:%M}"


def number(value: float, language: str) -> str:
    """One decimal, a half rounded up like the card does."""
    text = f"{math.floor(value * 10 + 0.5 + 1e-9) / 10:g}"
    return text.replace(".", ",") if language == "nl" else text


def price_text(value: Optional[float], language: str) -> str:
    """"€0.33" / "€0,33" (as of 2026.11.57)."""
    if value is None:
        return "?"
    text = f"€{float(value):.2f}"
    return text.replace(".", ",") if language == "nl" else text


def windows_text(windows: list[list[int]], tz: tzinfo, now_epoch: int, language: str) -> str:
    if not windows:
        return ""
    parts = [f"{clock(a, tz, now_epoch, language)}-{datetime.fromtimestamp(int(b), tz):%H:%M}" for a, b in windows[:4]]
    if len(windows) > 4:
        parts.append("...")
    return t(language, "windows", list=", ".join(parts))


def buttons(entry_id: str, token: str, items: list[tuple[str, str]]) -> list[dict[str, Any]]:
    return [{"action": action_id(entry_id, token, what), "title": title} for what, title in items]


def reply(entry_id: str, token: str, what: str, language: str, placeholder_key: str,
          title_key: str = "reply") -> list[dict[str, Any]]:
    return [
        {
            "action": action_id(entry_id, token, what),
            "title": t(language, title_key),
            "behavior": "textInput",
            "textInputButtonTitle": t(language, "send"),
            "textInputPlaceholder": t(language, placeholder_key),
        }
    ]


def payload(language: str, message: str, tag: str, actions: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
    """The notify service call data."""
    data: dict[str, Any] = {"tag": tag, "group": "ess_manager_ev"}
    if actions:
        data["actions"] = actions
    return {"title": t(language, "title"), "message": message, "data": data}


def clear(tag: str) -> dict[str, Any]:
    return {"message": "clear_notification", "data": {"tag": tag}}
