"""Predicted charging sessions are proposals until they're taken over (2026.12.24.11)."""
from datetime import datetime, timedelta, timezone

import pytest

from custom_components.ess_manager import ev, ev_runtime

TZ = timezone.utc
NOW = datetime(2026, 11, 3, 10, 0, tzinfo=TZ)
HOUR = 3600
AT = int(NOW.timestamp()) + 3 * HOUR
SID = "h:2026-11-03T13"
CONF = {"phases": 3, "min_current": 6, "max_current": 16, "predict": True, "cars": []}


def session(start=AT, sid=SID, kwh=12.0):
    return {"id": sid, "start": start, "kwh": kwh, "mode": ev.MODE_FIXED, "current_a": 16, "car": None,
            "start_soc": None, "target_soc": None, "enabled": True, "label": ev.LABEL_HISTORY}


@pytest.fixture
def predict(monkeypatch):
    found = [session()]
    monkeypatch.setattr(ev, "detect_sessions", lambda *a, **k: [dict(s) for s in found])
    return found


def runtime():
    rt = ev_runtime.EvRuntime()
    rt.history = ({}, None)
    return rt


def cycle(rt, now=NOW, power=0.0, energy=100.0, **more):
    total, attr = rt.update(CONF, now, TZ, 6, [0.0] * 121, power, energy, **more)
    return round(sum(total), 1), {s["id"]: s for s in attr["sessions"]}, attr


def test_a_proposal_is_shown_but_not_counted(predict):
    total, rows, attr = cycle(runtime())
    assert total == 0 and attr["total_kwh"] == 0
    assert rows[SID]["proposed"] and not rows[SID]["enabled"] and rows[SID]["kwh"] == 12.0 and rows[SID]["end"]


def test_taken_over_counts_and_stays_when_the_history_changes(predict):
    rt = runtime()
    cycle(rt)
    rt.save(SID, {"enabled": True}, int(NOW.timestamp()))
    total, rows, _ = cycle(rt)
    assert total == 12.0 and rows[SID]["label"] == "accepted" and not rows[SID]["proposed"]
    # moved by an hour: the taken-over one stays, no second one is asked; over a restart too
    predict[:] = [session(AT + HOUR, "h:2026-11-03T14", 9.0)]
    again = runtime()
    again.restore(rt.as_store())
    total, rows, _ = cycle(again)
    assert total == 12.0 and list(rows) == [SID]
    # another day is a new proposal
    predict.append(session(AT + 24 * HOUR, "h:2026-11-04T13"))
    assert cycle(again)[1]["h:2026-11-04T13"]["proposed"]


def test_switched_off_and_edited(predict):
    rt = runtime()
    cycle(rt)
    rt.save(SID, {"kwh": 5.0}, int(NOW.timestamp()))
    total, rows, _ = cycle(rt)
    assert total == 5.0 and rows[SID]["label"] == "edited"
    rt.save(SID, {"enabled": False}, int(NOW.timestamp()))
    total, rows, _ = cycle(rt)
    assert total == 0 and not rows[SID]["proposed"] and not rows[SID]["enabled"]
    rt.remove(SID)
    assert cycle(rt)[1][SID]["proposed"]


def test_declined_is_gone_until_undone(predict):
    rt = runtime()
    cycle(rt)
    rt.save(SID, {"declined": True}, int(NOW.timestamp()))
    assert cycle(rt)[1] == {}
    predict[:] = [session(AT + HOUR, "h:2026-11-03T14")]
    assert cycle(rt)[1] == {}
    predict[:] = [session()]
    rt.remove(SID)
    assert cycle(rt)[1][SID]["proposed"]
    with pytest.raises(ValueError):
        rt.save("m:x", {"declined": True}, int(NOW.timestamp()))


def test_an_edit_from_before_the_update_still_counts(predict):
    rt = runtime()
    rt.restore({"overrides": {SID: {"kwh": 7.0}}})
    total, rows, _ = cycle(rt)
    assert total == 7.0 and rows[SID]["label"] == "edited"


def test_charging_takes_the_proposal_over(predict):
    rt = runtime()
    cycle(rt)
    total, rows, _ = cycle(rt, NOW + timedelta(hours=3, minutes=5), 11000.0)
    assert rows[SID]["running"] and rows[SID]["enabled"] and total > 0
    rt.remove(SID)
    assert cycle(rt, NOW + timedelta(hours=3, minutes=6), 11000.0)[1][SID]["enabled"]


def test_charging_during_the_update_goes_on(predict):
    rt = runtime()
    rt.restore({"running": {"id": SID, "energy_start": 100.0, "low_since": None}})
    total, rows, _ = cycle(rt, NOW + timedelta(hours=3, minutes=5), 11000.0)
    assert rows[SID]["enabled"] and not rows[SID]["proposed"] and total > 0


def test_charging_after_declining_is_a_session_of_its_own(predict):
    rt = runtime()
    cycle(rt)
    rt.save(SID, {"declined": True}, int(NOW.timestamp()))
    rows = cycle(rt, NOW + timedelta(hours=3, minutes=5), 11000.0)[1]
    assert len(rows) == 1 and next(iter(rows)).startswith("m:")


def victron(connected):
    return {"connected": connected, "status": "connected" if connected else "disconnected", "entry_id": "e", "language": "nl",
            "notify": True, "prices": [], "price_start": 0}


@pytest.mark.parametrize("declined", [False, True])
def test_plugging_in_takes_an_open_proposal_over_not_a_declined_one(predict, monkeypatch, declined):
    monkeypatch.setattr(ev, "detect_connections", lambda *a, **k: [dict(s) for s in predict])
    rt = runtime()
    rt.log_since = int(NOW.timestamp()) - 100 * 86400
    rt.morning_day = NOW.date().isoformat()
    cycle(rt, victron=victron(False))
    if declined:
        rt.save(SID, {"declined": True}, int(NOW.timestamp()))
    cycle(rt, NOW + timedelta(hours=2), victron=victron(True))
    assert rt.flow["choice"] == (None if declined else "asap")
    assert rt.flow["step"] == ("choice" if declined else "confirm")


def test_plugging_in_prefers_the_session_in_the_planning(predict, monkeypatch):
    planned, open_ = "h:2026-11-03T14", SID
    predict.append(session(AT + HOUR, planned))
    monkeypatch.setattr(ev, "detect_connections", lambda *a, **k: [dict(s) for s in predict])
    rt = runtime()
    rt.log_since = int(NOW.timestamp()) - 100 * 86400
    rt.morning_day = NOW.date().isoformat()
    cycle(rt, victron=victron(False))
    rt.save(planned, {"enabled": True}, int(NOW.timestamp()))
    cycle(rt, NOW + timedelta(hours=3), victron=victron(True))
    assert rt.flow["adopted"] == planned and open_ in rt.flow["covered"]


@pytest.mark.parametrize("answer", ["m_yes", "m_no"])
def test_the_morning_question_answers_the_proposal(predict, answer):
    rt = runtime()
    _, _, _ = cycle(rt, notify={"entry_id": "e", "language": "nl", "notify": True, "notify_services": []})
    ask = rt.morning[SID]
    assert "overnemen?" in rt.outbox[-1]["payload"]["message"]
    rt._answer_morning(ask["token"], f"{answer}={SID}", None, int(NOW.timestamp()))
    total, rows, _ = cycle(rt)
    assert (total == 12.0 and rows[SID]["enabled"]) if answer == "m_yes" else rows == {}


async def test_the_card_services_accept_both_answers(hass):
    from custom_components.ess_manager.services import SAVE_SCHEMA
    assert SAVE_SCHEMA({"id": SID, "declined": True})["declined"] is True
