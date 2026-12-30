"""Sharing the diagnostics with the maker (as of 2026.12.32) - share.py."""
import base64
import json
import re
import struct
import zlib

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ess_manager import share as sh

from .conftest import BASE_DATA, base_states

SERVER = X25519PrivateKey.generate()
SWITCH = "switch.thuis_share_diagnostics"


def opened(blob):
    """(header, content) the way the server opens a packet."""
    size = struct.unpack(">H", blob[5:7])[0]
    header = blob[7:7 + size]
    once, sealed = blob[7 + size:39 + size], blob[39 + size:-64]
    h = json.loads(header)
    Ed25519PublicKey.from_public_bytes(base64.b64decode(h["key"])).verify(blob[-64:], b"ess-diag-v1 packet\0" + blob[:-64])
    server_key = SERVER.public_key().public_bytes_raw()
    secret = HKDF(hashes.SHA256(), 32, once + server_key, b"ess-diag-v1 content").derive(
        SERVER.exchange(X25519PublicKey.from_public_bytes(once)))
    return h, json.loads(zlib.decompress(ChaCha20Poly1305(secret).decrypt(bytes(12), sealed, blob[:5] + header)))


class Server:
    """Answers like the real one; `raw` is what something in between says."""

    def __init__(self, mock):
        self.mock, self.state, self.raw, self.got = mock, "unknown", None, []
        self.reset()

    def reset(self):
        self.mock.clear_requests()
        self.mock.get(re.compile(re.escape(sh.URL) + "/status/[0-9a-f]{32}$"), side_effect=self._status)
        self.mock.post(sh.URL + "/send", side_effect=self._send)

    def _answer(self, method, url, status, code=200):
        from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMockResponse

        text = self.raw if self.raw is not None else json.dumps({"status": status})
        return AiohttpClientMockResponse(method, url, status=code, text=text)

    async def _status(self, method, url, data):
        return self._answer(method, url, self.state)

    async def _send(self, method, url, data):
        if self.raw is None:
            h, content = opened(data)
            self.got.append((h, content))
            if h["kind"] == "enroll":
                self.state = "pending"
            elif self.state == "approved":
                return self._answer(method, url, "received")
        return self._answer(method, url, self.state)

    def kinds(self):
        return [h["kind"] for h, _ in self.got]


@pytest.fixture
def server(aioclient_mock, monkeypatch):
    monkeypatch.setattr(sh, "SERVER_KEY", base64.b64encode(SERVER.public_key().public_bytes_raw()).decode())
    return Server(aioclient_mock)


async def _start(hass):
    base_states(hass, dt_util.now())
    entry = MockConfigEntry(domain="ess_manager", version=2, title="Thuis", data=BASE_DATA)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry, hass.data["ess_manager"][entry.entry_id]["coordinator"]


async def _switch(hass, on):
    await hass.services.async_call("switch", "turn_on" if on else "turn_off", {"entity_id": SWITCH}, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)


async def _tick(hass, co, freezer, minutes=0):
    freezer.tick(minutes * 60)
    await co.share.async_tick()
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_off_by_default_sends_nothing(hass, freezer, server, aioclient_mock):
    entry, co = await _start(hass)
    assert hass.states.get(SWITCH).state == "off"
    for _ in range(3):
        co.share.start()
        await _tick(hass, co, freezer, 600)
    assert aioclient_mock.call_count == 0 and co.share._key is None


async def test_from_request_to_daily(hass, freezer, server, hass_storage):
    freezer.move_to("2026-12-30 09:00:00+01:00")
    entry, co = await _start(hass)
    await _switch(hass, True)
    st = hass.states.get(SWITCH)
    assert st.state == "on" and st.attributes["state"] == "pending"
    assert re.fullmatch(r"[A-Z2-9]{4}-[A-Z2-9]{4}", st.attributes["control_code"])
    assert server.kinds() == ["enroll"] and server.got[0][1] == {"name": "Thuis", "version": server.got[0][1]["version"]}
    await _tick(hass, co, freezer, 5)
    assert server.kinds() == ["enroll"]
    # approved: the first one goes at once
    server.state = "approved"
    await _tick(hass, co, freezer, 5)
    assert server.kinds() == ["enroll", "diagnosis"]
    header, content = server.got[1]
    assert set(content) == {"home_assistant", "data"} and content["data"]["entry"]["title"] == "Thuis"
    assert content["data"]["data"]["battery_soc_percent"] == 60
    key = hass_storage[f"ess_manager_{entry.entry_id}_share"]["data"]["key"]
    assert key not in json.dumps(content) and st.attributes["control_code"] not in json.dumps(content)
    assert hass.states.get(SWITCH).attributes["last_sent"]
    # after that every night, between 00:30 and 05:00
    sent = []
    for _ in range(3 * 24 * 12):
        n = len(server.got)
        await _tick(hass, co, freezer, 5)
        if len(server.got) > n:
            sent.append(dt_util.now())
    assert len(sent) == 3 and len({(t.hour, t.minute) for t in sent}) == 1
    assert (0, 30) <= (sent[0].hour, sent[0].minute) <= (5, 5)
    seqs = [h["seq"] for h, _ in server.got]
    assert seqs == sorted(set(seqs))
    # a restart: still approved, nothing extra
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    co = hass.data["ess_manager"][entry.entry_id]["coordinator"]
    n = len(server.got)
    await _tick(hass, co, freezer, 5)
    assert co.share.state == "approved" and len(server.got) == n
    # off: the server hears it, and nothing more is sent
    await _switch(hass, False)
    assert server.kinds()[-1] == "stop" and server.got[-1][1] == {"wipe": False}
    n = len(server.got)
    await _tick(hass, co, freezer, 24 * 60)
    assert len(server.got) == n and hass.states.get(SWITCH).attributes["state"] is None


async def test_a_diagnosis_also_when_the_cycle_fails(hass, freezer, server):
    entry, co = await _start(hass)
    hass.states.async_set("sensor.soc", "unavailable")
    await co.async_refresh()
    assert not co.last_update_success
    await _switch(hass, True)
    server.state = "approved"
    await _tick(hass, co, freezer, 5)
    assert server.got[-1][1]["data"]["coordinator"]["last_update_success"] is False
    assert hass.states.get(SWITCH).state == "on"


@pytest.mark.parametrize("raw", ["<html>Just a moment...</html>", "", "[]", '{"status": 5}', '{"status": "restart"}', '{"status": "later"}'])
async def test_something_in_between_changes_nothing(hass, freezer, server, raw):
    """A page of Cloudflare (also a 403) isn't the server saying no."""
    entry, co = await _start(hass)
    await _switch(hass, True)
    server.state = "approved"
    await _tick(hass, co, freezer, 5)
    server.raw = raw
    await _tick(hass, co, freezer, 24 * 60)
    st = hass.states.get(SWITCH)
    assert st.attributes["state"] == "approved" and st.attributes["error"] == "failed"
    # slower and slower
    calls = server.mock.call_count
    for _ in range(12 * 12):
        await _tick(hass, co, freezer, 5)
    assert 3 <= server.mock.call_count - calls <= 8
    server.raw, n = None, len(server.got)
    for _ in range(12 * 5):
        await _tick(hass, co, freezer, 5)
    assert len(server.got) >= n + 1 and hass.states.get(SWITCH).attributes["error"] is None


async def test_refused_gone_and_back(hass, freezer, server):
    entry, co = await _start(hass)
    await _switch(hass, True)
    server.state = "refused"
    await _tick(hass, co, freezer, 5)
    assert hass.states.get(SWITCH).attributes["state"] == "refused"
    # the maker approves it after all
    server.state = "approved"
    await _tick(hass, co, freezer, 6 * 60 + 5)
    assert co.share.state == "approved" and server.kinds().count("diagnosis") == 1
    # disconnected there: it doesn't ask again by itself
    server.state = "unknown"
    await _tick(hass, co, freezer, 24 * 60)
    assert co.share.state == "gone"
    for _ in range(5):
        await _tick(hass, co, freezer, 24 * 60)
    assert server.kinds().count("enroll") == 1
    # off and on: a new request, with the same key
    code = co.share.code
    await _switch(hass, False)
    await _switch(hass, True)
    assert co.share.state == "pending" and co.share.code == code and server.kinds().count("enroll") == 2


async def test_a_lost_request_is_asked_again(hass, freezer, server):
    entry, co = await _start(hass)
    await _switch(hass, True)
    server.state = "unknown"
    await _tick(hass, co, freezer, 5)
    assert co.share.state == "asking"
    await _tick(hass, co, freezer, 15)
    assert co.share.state == "pending" and server.kinds() == ["enroll", "enroll"]


async def test_clock_and_too_big(hass, freezer, server):
    freezer.move_to("2026-12-30 06:00:00+01:00")
    entry, co = await _start(hass)
    await _switch(hass, True)
    server.raw = '{"status": "clock", "now": 1}'
    await _tick(hass, co, freezer, 5)
    assert hass.states.get(SWITCH).attributes["error"] == "clock"
    server.raw, server.state = None, "approved"
    await _tick(hass, co, freezer, 20)
    assert hass.states.get(SWITCH).attributes["error"] is None
    server.raw = '{"status": "too_big"}'
    await _tick(hass, co, freezer, 24 * 60)
    n = server.mock.call_count
    for _ in range(12):
        await _tick(hass, co, freezer, 60)
    assert server.mock.call_count == n        # not again today


async def test_deleted_installation_says_goodbye(hass, freezer, server, hass_storage):
    entry, co = await _start(hass)
    await _switch(hass, True)
    server.state = "approved"
    await _tick(hass, co, freezer, 5)
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert server.kinds()[-1] == "stop" and f"ess_manager_{entry.entry_id}_share" not in hass_storage


async def test_the_hours_go_along(hass, freezer, server, monkeypatch):
    """(2026.12.33) a whole year the first time, then the last days; a failure never means sending again and again."""
    asked, fail = [], []

    async def hours(_hass, conf, known, now):
        assert conf["battery_soc_entity"] == "sensor.soc"
        if fail:
            raise RuntimeError("recorder")
        asked.append(known)
        return {"start": 0, "solar": [1.0]}, int(now)

    monkeypatch.setattr(sh, "async_energy_hours", hours)
    freezer.move_to("2026-12-30 09:00:00+01:00")
    entry, co = await _start(hass)
    await _switch(hass, True)
    server.state = "approved"
    await _tick(hass, co, freezer, 5)
    assert server.got[-1][1]["energy"] == {"start": 0, "solar": [1.0]} and asked == [None]
    first = co.share.energy_to
    await _tick(hass, co, freezer, 24 * 60)
    assert asked == [None, first] and server.kinds().count("diagnosis") == 2
    # it can't be read: the diagnosis goes without, once, and nothing is skipped the next time
    reached = co.share.energy_to
    fail.append(1)
    await _tick(hass, co, freezer, 24 * 60)
    assert "energy" not in server.got[-1][1] and co.share.energy_to == reached
    # an installation of 2026.12.32 that already sent today: the hours follow at once, and only once
    co.share.energy_to = None
    co.share._tried = None
    for _ in range(6):
        await _tick(hass, co, freezer, 5)
    assert server.kinds().count("diagnosis") == 4 and co.share.energy_to is None
    fail.clear()
    await _tick(hass, co, freezer, 24 * 60)
    assert server.got[-1][1]["energy"] and co.share.energy_to
    # disconnected and approved again there: from the start
    server.state = "refused"
    await _tick(hass, co, freezer, 24 * 60)
    server.state = "approved"
    await _tick(hass, co, freezer, 24 * 60)
    assert asked[-1] is None


async def test_share_history(hass, freezer, server, monkeypatch, hass_read_only_user):
    parts = [{"energy": {"start": 7200 + i * 36000, "step": 3600, "import": [1.0] * 10, "export": None, "solar": None, "battery_charge": None,
                         "battery_discharge": None, "soc": None}, "costs": [["2020-01-01", 1.0, 0.5]] if i == 0 else []} for i in range(3)]

    async def history(_hass, conf, now):
        for part in parts:
            yield part

    async def share(**kw):
        return await hass.services.async_call("ess_manager", "share_history", {}, blocking=True, return_response=True, **kw)

    monkeypatch.setattr(sh, "async_energy_history", history)
    entry, co = await _start(hass)
    with pytest.raises(ServiceValidationError):
        await share()
    await _switch(hass, True)
    server.state = "approved"
    await _tick(hass, co, freezer, 5)
    sent = co.share.sent
    assert await share() == {"from": "1970-01-01T02:00:00+00:00", "to": "1970-01-02T08:00:00+00:00", "hours": 30, "days_with_costs": 1, "packets": 3}
    assert server.kinds()[-3:] == ["history"] * 3 and [c for _, c in server.got[-3:]] == parts
    assert len({h["seq"] for h, _ in server.got}) == len(server.got) and co.share.sent == sent
    # an older server, no server: it's told, and the nightly one doesn't notice
    for raw, err in (('{"status": "invalid"}', ServiceValidationError), ("<html>", HomeAssistantError)):
        server.raw = raw
        with pytest.raises(err):
            await share()
        assert co.share.error is None and co.share._next <= dt_util.utcnow().timestamp()
    server.raw = None
    with pytest.raises(Unauthorized):
        await share(context=Context(user_id=hass_read_only_user.id))


async def test_on_the_card(hass, server):
    entry, co = await _start(hass)
    await co.async_refresh()
    await hass.async_block_till_done()
    state = next(s for s in hass.states.async_all("sensor") if "card_entities" in s.attributes)
    assert state.attributes["card_entities"]["settings"]["share_diagnostics"] == SWITCH


async def _share_now(hass, **kw):
    await hass.services.async_call("ess_manager", "share_now", {}, blocking=True, **kw)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_share_now(hass, freezer, server, monkeypatch, hass_read_only_user):
    async def hours(_hass, conf, known, now):
        return {"start": 0, "solar": [1.0]}, int(now)

    monkeypatch.setattr(sh, "async_energy_hours", hours)
    freezer.move_to("2026-12-30 09:00:00+01:00")
    entry, co = await _start(hass)
    # off, or not approved yet: nothing goes out
    for _ in range(2):
        with pytest.raises(ServiceValidationError):
            await _share_now(hass)
        assert "diagnosis" not in server.kinds()
        await _switch(hass, True)
    server.state = "approved"
    await _tick(hass, co, freezer, 5)
    assert server.kinds().count("diagnosis") == 1
    # at once, as often as asked, and the nightly one still goes
    freezer.tick(60)
    before = hass.states.get(SWITCH).attributes["last_sent"]
    await _share_now(hass)
    assert server.kinds().count("diagnosis") == 2 and hass.states.get(SWITCH).attributes["last_sent"] > before
    await _tick(hass, co, freezer, 10)
    assert server.kinds().count("diagnosis") == 2
    await _tick(hass, co, freezer, 24 * 60)
    assert server.kinds().count("diagnosis") == 3
    # no server: it's told, tried again by itself, and then it's done
    server.raw = "<html>"
    with pytest.raises(HomeAssistantError):
        await _share_now(hass)
    assert hass.states.get(SWITCH).attributes["error"] == "failed"
    server.raw = None
    await _tick(hass, co, freezer, 20)
    await _tick(hass, co, freezer, 20)
    assert server.kinds().count("diagnosis") == 4 and hass.states.get(SWITCH).attributes["error"] is None
    # pressed again although the last one couldn't be sent for a while: doesn't wait for that
    server.raw = "<html>"
    with pytest.raises(HomeAssistantError):
        await _share_now(hass)
    server.raw = None
    await _share_now(hass)
    assert server.kinds().count("diagnosis") == 5
    # too big: not again and again
    server.raw = '{"status": "too_big"}'
    with pytest.raises(HomeAssistantError):
        await _share_now(hass)
    n = server.mock.call_count
    await _tick(hass, co, freezer, 60)
    assert server.mock.call_count == n
    server.raw = None
    # only for admins
    with pytest.raises(Unauthorized):
        await _share_now(hass, context=Context(user_id=hass_read_only_user.id))
    # disconnected there: the state says so
    server.state = "refused"
    await _share_now(hass)
    assert hass.states.get(SWITCH).attributes["state"] == "refused"
    # switched off with one still due: nothing goes out any more
    await _switch(hass, False)
    with pytest.raises(ServiceValidationError):
        await _share_now(hass)
    n = server.kinds().count("diagnosis")
    await _tick(hass, co, freezer, 24 * 60)
    assert server.kinds().count("diagnosis") == n
