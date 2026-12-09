import re

import aiohttp
import pytest
from aioresponses import aioresponses

from custom_components.palgate_app.client import (
    BASE_URL,
    AppSession,
    CannotConnect,
    CommandNotConfirmed,
    CommandThrottled,
    Gate,
    InvalidAuth,
    PalGateClient,
    PalGateError,
    PermissionDenied,
    RateLimited,
    RequestTimedOut,
)

PHONE = "972500000000"
TOKEN = "000102030405060708090A0B0C0D0E0F"
GATE = Gate("4G123456789", 1, "Test gate")


@pytest.fixture
async def client():
    async with aiohttp.ClientSession() as session:
        yield PalGateClient(session, AppSession(PHONE, TOKEN))


async def test_only_permitted_outputs_are_entities(client):
    with aioresponses() as mock:
        mock.get(
            f"{BASE_URL}/devices",
            payload={
                "devices": [
                    {"id": GATE.device_id, "output1": True, "customName1": "Entrance", "output2": False},
                    {"id": "4G987654321", "output1": True, "output2": True, "name2": "Exit"},
                    {"id": "../bad", "output1": True},
                ]
            },
        )
        gates = await client.get_gates()
        assert [(g.device_id, g.output, g.name) for g in gates] == [
            (GATE.device_id, 1, "Entrance"),
            ("4G987654321", 1, "4G987654321"),
            ("4G987654321", 2, "Exit"),
        ]
        request = next(iter(mock.requests.values()))[0]
        assert request.kwargs["headers"]["x-bt-token"].startswith("01")
        assert request.kwargs["allow_redirects"] is False


@pytest.mark.parametrize(
    "status,exception",
    [(401, InvalidAuth), (403, PermissionDenied), (429, RateLimited), (503, CannotConnect)],
)
async def test_http_errors_are_sanitized(client, status, exception):
    with aioresponses() as mock:
        mock.get(f"{BASE_URL}/devices", status=status, payload={"msg": TOKEN + PHONE})
        with pytest.raises(exception) as exc:
            await client.get_gates()
        assert TOKEN not in str(exc.value)
        assert PHONE not in str(exc.value)


async def test_payload_permission_failure_is_not_a_success(client):
    with aioresponses() as mock:
        mock.get(f"{BASE_URL}/devices", payload={"status": "failed", "msg": "not authorized"})
        with pytest.raises(PermissionDenied):
            await client.get_gates()


async def test_malformed_device_list_rejected(client):
    with aioresponses() as mock:
        mock.get(f"{BASE_URL}/devices", payload={"devices": {}})
        with pytest.raises(CannotConnect):
            await client.get_gates()


async def test_sms_handshake_and_verification(client):
    pattern = re.compile(re.escape(BASE_URL) + r"/un/.*")
    with aioresponses() as mock:
        mock.get(pattern, payload={"ts": 1700000000})
        mock.post(f"{BASE_URL}/un/k11", payload={"k": "01" * 16})
        mock.post(pattern, payload={"k": "02" * 16, "pn": PHONE})
        mock.post(pattern, payload={"user": {"id": PHONE, "token": TOKEN}})
        challenge = await client.request_sms(PHONE)
        credentials = await client.verify_sms(challenge, "123456")
        assert credentials.phone == PHONE
        assert credentials.token == TOKEN
        assert len(challenge.verification_key) == 32
        assert PHONE not in repr(challenge)
        calls = [c for values in mock.requests.values() for c in values]
        assert not any("open-gate" in str(key) for key in mock.requests)
        assert calls[-1].kwargs["json"]["code"] == "123456"


async def test_sms_security_refusal_stops_before_code_verification(client):
    pattern = re.compile(re.escape(BASE_URL) + r"/un/.*")
    with aioresponses() as mock:
        mock.get(pattern, payload={"ts": 1700000000})
        mock.post(f"{BASE_URL}/un/k11", payload={"k": "01" * 16, "p": "app proof challenge"})
        mock.post(pattern, status=400, payload={"status": "failed", "msg": "Security check not passed!"})
        with pytest.raises(PalGateError):
            await client.request_sms(PHONE)
        assert sum(len(v) for v in mock.requests.values()) == 3


async def test_different_account_in_login_response_rejected(client):
    from custom_components.palgate_app.client import LoginChallenge

    challenge = LoginChallenge(PHONE, "IL", "test", "01" * 16)
    with aioresponses() as mock:
        mock.post(
            re.compile(re.escape(BASE_URL) + r"/un/verify/code/.*"),
            payload={"user": {"id": "972500000001", "token": TOKEN}},
        )
        with pytest.raises(InvalidAuth):
            await client.verify_sms(challenge, "123456")


async def test_physical_action_timeout_is_never_retried(client):
    with aioresponses() as mock:
        mock.get(re.compile(re.escape(BASE_URL) + r"/device/.*/open-gate.*"), exception=TimeoutError())
        with pytest.raises(RequestTimedOut):
            await client.open_gate(GATE)
        with pytest.raises(CommandThrottled, match="Wait"):
            await client.open_gate(GATE)
        assert sum(len(v) for v in mock.requests.values()) == 1


@pytest.mark.parametrize(
    "payload,reason,confirmed",
    [
        ({"confirmed": False}, "not_confirmed", False),
        ({}, "invalid_confirmation", None),
        ({"confirmed": None}, "invalid_confirmation", None),
        ({"confirmed": 1}, "invalid_confirmation", None),
        ({"confirmed": 0}, "invalid_confirmation", None),
        ({"confirmed": "true"}, "invalid_confirmation", None),
        ({"confirmed": []}, "invalid_confirmation", None),
        ({"confirmed": {}}, "invalid_confirmation", None),
        ({"confirmed": False, "groupViolation": True}, "group_violation", False),
        ({"confirmed": False, "timerEvent": True}, "timer_event", False),
        ({"groupViolation": True}, "group_violation", None),
        ({"timerEvent": True}, "timer_event", None),
        ({"confirmed": False, "groupViolation": "true", "timerEvent": 1}, "not_confirmed", False),
    ],
)
async def test_unconfirmed_response_is_rejected_without_retry(client, payload, reason, confirmed):
    with aioresponses() as mock:
        mock.get(re.compile(re.escape(BASE_URL) + r"/device/.*/open-gate.*"), payload=payload)
        with pytest.raises(CommandNotConfirmed) as exc:
            await client.open_gate(GATE)
        assert exc.value.reason == reason
        assert exc.value.confirmed is confirmed
        assert sum(len(v) for v in mock.requests.values()) == 1


async def test_explicit_confirmation_takes_precedence_over_other_flags(client):
    with aioresponses() as mock:
        mock.get(
            re.compile(re.escape(BASE_URL) + r"/device/.*/open-gate.*"),
            payload={"confirmed": True, "groupViolation": True, "timerEvent": True},
        )
        await client.open_gate(GATE)
        assert sum(len(v) for v in mock.requests.values()) == 1


async def test_open_uses_requested_output_and_one_request(client):
    with aioresponses() as mock:
        mock.get(
            re.compile(re.escape(BASE_URL) + r"/device/.*/open-gate.*"),
            payload={"status": "ok", "confirmed": True},
        )
        await client.open_gate(Gate(GATE.device_id, 2, "Exit"))
        key = next(iter(mock.requests))
        assert key[1].query["outputNum"] == "2"
        assert key[1].query["openBy"] == "100"
        assert sum(len(v) for v in mock.requests.values()) == 1


async def test_device_metadata_is_allowlisted_and_preserves_missing_values(client):
    with aioresponses() as mock:
        mock.get(
            f"{BASE_URL}/devices",
            payload={
                "devices": [
                    {
                        "id": GATE.device_id,
                        "output1": True,
                        "model": "Test controller",
                        "versionNum": 123.5,
                        "output1Disabled": False,
                        "key": TOKEN,
                        "address": "Private address",
                    },
                    {
                        "id": "TEST2",
                        "output1": True,
                        "model": {},
                        "versionNum": True,
                        "output1Disabled": "false",
                    },
                ]
            },
        )
        gates = await client.get_gates()
        assert gates[0].model == "Test controller"
        assert gates[0].firmware == "123.5"
        assert gates[0].output_disabled is False
        assert gates[1].model is None and gates[1].firmware is None and gates[1].output_disabled is None
        assert not hasattr(gates[0], "key")
        assert not hasattr(gates[0], "address")
