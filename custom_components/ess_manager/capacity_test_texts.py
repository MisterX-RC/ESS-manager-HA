"""The capacity test's messages on the phone and its errors (as of 2026.12.25),
in English and Dutch - pure Python."""
from __future__ import annotations

from typing import Any, Optional

PREFIX = "ESSCT:"
TAG = "ess_manager_capacity_test"

TEXTS = {
    "en": {
        "title": "Capacity test",
        "ask": "Tomorrow suits the yearly capacity test. ESS Manager then sells the battery empty from {start} and is done around {end}; the sun fills it again. Expected proceeds: {gain}. Is that all right?",
        "ask_today": "Today suits the yearly capacity test. ESS Manager then sells the battery empty from {start} and is done around {end}; the sun fills it again. Expected proceeds: {gain}. Is that all right?",
        "allow": "Allow",
        "skip": "Skip",
        "result": "Your battery is empty at {empty} %. It really holds {capacity} kWh (was {was}). ESS Manager counts with this from now on; there's nothing you have to do.",
        "result_ok": "The battery still holds its full {was} kWh. Nothing changes.",
        "odd": "The test says the battery is empty at {empty} %, which is far from what was expected. ESS Manager doesn't use it yet and asks for a second test on the next day that suits.",
        "not_started": "The capacity test you allowed didn't start: {reason}. ESS Manager asks again on the next day that suits.",
        "stopped": "The capacity test was stopped early: {reason}. There's no outcome; ESS Manager asks again on the next day that suits.",
        "mismatch": "The SmartShunt doesn't seem to count with the new capacity yet. Check its Battery capacity setting, or undo the change on the battery card.",
        "sun": "there's too little sun to fill the battery again",
        "reserve": "the battery is needed for the house then",
        "free": "a charge from the grid or a price spike sale is planned",
        "charged": "the battery wasn't full shortly before",
        "price": "the price isn't good enough",
        "late": "the planned moment has passed",
        "no_control": "Automatic control was off",
        "control_off": "Automatic control was switched off",
        "sensor": "a sensor of the battery gave no value",
        "no_power": "the inverter gave (almost) no power any more - it may have a cut-off voltage of its own",
        "too_long": "it took much longer than expected",
        "gap": "Home Assistant was away for too long",
        "update_failed": "ESS Manager couldn't work out its plan",
        "missing_cell": "The capacity test needs a sensor for the lowest cell voltage. Choose it in the integration (Configure, full charge and balancing).",
        "missing_power": "The capacity test needs a sensor for the battery's power. Choose it in the integration (Configure, battery limits).",
        "missing_control": "The capacity test needs direct control: ESS Manager has to send the setpoint itself (Configure).",
        "too_close": "Too close to the cut-off voltage of {cutoff} V: at least {least} V.",
        "nothing": "There's nothing to do this for right now.",
    },
    "nl": {
        "title": "Capaciteitstest",
        "ask": "Morgen is geschikt voor de jaarlijkse capaciteitstest. ESS Manager verkoopt de accu dan rustig leeg vanaf {start} en is rond {end} klaar; daarna vult de zon hem weer. Verwachte opbrengst: {gain}. Mag dat?",
        "ask_today": "Vandaag is geschikt voor de jaarlijkse capaciteitstest. ESS Manager verkoopt de accu dan rustig leeg vanaf {start} en is rond {end} klaar; daarna vult de zon hem weer. Verwachte opbrengst: {gain}. Mag dat?",
        "allow": "Toestaan",
        "skip": "Overslaan",
        "result": "Je accu is leeg bij {empty} %. Hij kan echt {capacity} kWh kwijt (was {was}). ESS Manager rekent hier nu mee; je hoeft niets te doen.",
        "result_ok": "In de accu past nog steeds de volle {was} kWh. Er verandert niets.",
        "odd": "Volgens de test is de accu leeg bij {empty} %. Dat wijkt ver af van wat verwacht werd. ESS Manager gebruikt het nog niet en vraagt op de volgende geschikte dag om een tweede test.",
        "not_started": "De capaciteitstest die je had toegestaan is niet gestart: {reason}. ESS Manager vraagt het opnieuw op de volgende geschikte dag.",
        "stopped": "De capaciteitstest is eerder gestopt: {reason}. Er is geen uitslag; ESS Manager vraagt het opnieuw op de volgende geschikte dag.",
        "mismatch": "De SmartShunt lijkt nog niet met de nieuwe capaciteit te rekenen. Controleer de instelling voor de accucapaciteit in de SmartShunt, of maak de wijziging op de batterijkaart ongedaan.",
        "sun": "er komt te weinig zon om de accu weer te vullen",
        "reserve": "de accu is dan nodig voor het huis",
        "free": "er staat laden uit het net of een piekverkoop gepland",
        "charged": "de accu is kort ervoor niet vol geweest",
        "price": "de prijs is niet goed genoeg",
        "late": "het geplande moment is voorbij",
        "no_control": "Automatic control stond uit",
        "control_off": "Automatic control is uitgezet",
        "sensor": "een sensor van de accu gaf geen waarde",
        "no_power": "de omvormer leverde (bijna) geen vermogen meer - mogelijk schakelt hij zelf uit op spanning",
        "too_long": "het duurde veel langer dan verwacht",
        "gap": "Home Assistant was te lang weg",
        "update_failed": "ESS Manager kon zijn planning niet maken",
        "missing_cell": "Voor de capaciteitstest is een sensor voor de laagste celspanning nodig. Kies die in de integratie (Configureren, vol laden en balanceren).",
        "missing_power": "Voor de capaciteitstest is een sensor voor het accuvermogen nodig. Kies die in de integratie (Configureren, accugrenzen).",
        "missing_control": "Voor de capaciteitstest moet ESS Manager het setpoint zelf sturen (Configureren).",
        "too_close": "Te dicht bij de uitschakelspanning van {cutoff} V: minstens {least} V.",
        "nothing": "Hier valt nu niets voor te doen.",
    },
}


def t(language: str, key: str, **values: Any) -> str:
    table = TEXTS.get((language or "en")[:2], TEXTS["en"])
    return table[key].format(**values) if values else table[key]


def num(value: float, language: str, digits: int = 1) -> str:
    text = f"{value:.{digits}f}"
    if digits == 1 and text.endswith(".0"):
        text = text[:-2]
    return text.replace(".", ",") if (language or "en")[:2] == "nl" else text


def action_id(entry_id: str, day: str, what: str) -> str:
    return f"{PREFIX}{entry_id}:{day}:{what}"


def parse_action(action: Any) -> Optional[tuple[str, str, str]]:
    """(entry id, day, allow / skip) of a tapped button, or None."""
    parts = action[len(PREFIX):].split(":") if isinstance(action, str) and action.startswith(PREFIX) else []
    return (parts[0], parts[1], parts[2]) if len(parts) == 3 and parts[2] in ("allow", "skip") else None
