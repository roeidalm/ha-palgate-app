"""Exercise mocked setup, account binding and malformed vendor responses."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady

from custom_components import palgate_app
from custom_components.palgate_app import button, cover, sensor
from custom_components.palgate_app.client import (
    AppSession,
    AppVerificationRequired,
    CannotConnect,
    CommandNotConfirmed,
    Gate,
    InvalidAuth,
    LoginChallenge,
    PalGateClient,
    PalGateError,
    RateLimited,
)
from custom_components.palgate_app.config_flow import PalGateAppConfigFlow
from custom_components.palgate_app.protocol import _aes

PHONE = "972500000000"
TOKEN = "000102030405060708090A0B0C0D0E0F"
GATE = Gate("TEST", 1, "Private location")


@pytest.fixture
def api():
    return PalGateClient(MagicMock(), AppSession(PHONE, TOKEN))


@pytest.fixture
def flow():
    instance = PalGateAppConfigFlow()
    instance.flow_id = "test"
    instance.hass = SimpleNamespace(config_entries=MagicMock(), async_add_executor_job=AsyncMock())
    instance.async_set_unique_id = AsyncMock()
    instance._abort_if_unique_id_configured = MagicMock()
    instance._client = SimpleNamespace(
        credentials=None,
        sync_clock=AsyncMock(),
        get_gates=AsyncMock(return_value=[GATE]),
        request_sms=AsyncMock(return_value=LoginChallenge(PHONE, "IL", "test", TOKEN)),
        verify_sms=AsyncMock(return_value=AppSession(PHONE, TOKEN)),
    )
    return instance


@pytest.mark.parametrize("gate", [Gate("../x", 1, "x"), Gate("TEST", 0, "x")])
async def test_invalid_gate_never_requests(api, gate):
    api._request = AsyncMock()
    with pytest.raises(ValueError):
        await api.open_gate(gate)
    api._request.assert_not_called()


@pytest.mark.parametrize("timestamp", [None, True, "1"])
async def test_invalid_clock_never_becomes_auth_timestamp(api, timestamp):
    api._request = AsyncMock(return_value={"ts": timestamp})
    with pytest.raises(CannotConnect):
        await api.sync_clock(PHONE)


@pytest.mark.parametrize(
    "status,payload,login,error",
    [
        (200, [], False, CannotConnect),
        (400, {}, False, PalGateError),
        (400, {}, True, InvalidAuth),
        (400, {"msg": "captcha"}, True, AppVerificationRequired),
    ],
)
async def test_bad_response_is_sanitized(api, status, payload, login, error):
    response = MagicMock(status=status)
    response.json = AsyncMock(return_value=payload)
    api._http.request.return_value.__aenter__ = AsyncMock(return_value=response)
    with pytest.raises(error):
        await api._request("GET", "test", login=login)


async def test_invalid_json_and_network_errors_are_safe(api):
    response = MagicMock(status=200)
    response.json = AsyncMock(side_effect=ValueError(TOKEN))
    api._http.request.return_value.__aenter__ = AsyncMock(return_value=response)
    assert await api._request("GET", "test") == {}
    api._http.request.side_effect = aiohttp.ClientError(TOKEN)
    with pytest.raises(CannotConnect) as error:
        await api._request("GET", "test")
    assert TOKEN not in str(error.value)
    api.credentials = None
    with pytest.raises(InvalidAuth):
        await api._request("GET", "test", authenticated=True)


@pytest.mark.parametrize("stage", ["country", "first", "second", "account"])
async def test_sms_challenges_cannot_change_account_or_accept_bad_keys(api, stage):
    api._request = AsyncMock(
        side_effect=[
            {"ts": 1700000000},
            {"k": "invalid" if stage == "first" else "01" * 16},
            {} if stage == "second" else {"k": "02" * 16, "pn": "972500000001"},
        ]
    )
    error = {
        "country": ValueError,
        "first": AppVerificationRequired,
        "second": CannotConnect,
        "account": InvalidAuth,
    }[stage]
    with pytest.raises(error):
        await api.request_sms(PHONE, "bad" if stage == "country" else "IL")


@pytest.mark.parametrize(
    "code,payload,error", [("abc", {}, ValueError), ("12345", {"user": None}, CannotConnect)]
)
async def test_invalid_verification(api, code, payload, error):
    api._request = AsyncMock(return_value=payload)
    with pytest.raises(error):
        await api.verify_sms(LoginChallenge(PHONE, "IL", "test", TOKEN), code)


async def test_non_device_rows_and_unknown_confirmation_reason(api):
    api._request = AsyncMock(return_value={"devices": [None, {"id": None}, {"id": "TEST", "output1": True}]})
    assert len(await api.get_gates()) == 1
    assert CommandNotConfirmed("arbitrary").reason == "invalid_confirmation"


@pytest.mark.parametrize("block,key", [(b"", bytes(16)), (bytes(16), b"")])
def test_invalid_aes_blocks_rejected(block, key):
    with pytest.raises(ValueError):
        _aes(block, key)


async def test_flow_menu_forms_and_api_creation(flow, monkeypatch):
    assert (await flow.async_step_user())["type"] == "menu"
    assert (await flow.async_step_reauth({}))["type"] == "menu"
    assert (await flow.async_step_import_file())["step_id"] == "import_file"
    assert (await flow.async_step_import_session())["step_id"] == "import_session"
    assert (await flow.async_step_code())["reason"] == "challenge_expired"
    flow._client = None
    monkeypatch.setattr("custom_components.palgate_app.config_flow.async_get_clientsession", lambda _: "http")
    assert flow._api()._http == "http"


@pytest.mark.parametrize("raw", [None, "x" * 16385, "א" * 8193, "[]", "{}"])
async def test_import_rejects_malformed_session_documents(flow, raw):
    assert (await flow.async_step_import_session({"session_json": raw}))["errors"][
        "base"
    ] == "invalid_session"


@pytest.mark.parametrize(
    "error,reason",
    [
        (InvalidAuth, "invalid_auth"),
        (RateLimited, "rate_limited"),
        (CannotConnect, "cannot_connect"),
        (PalGateError, "request_failed"),
    ],
)
async def test_import_failure_keeps_credentials_unpersisted(flow, error, reason):
    flow._client.sync_clock.side_effect = error()
    raw = json.dumps({"phone": PHONE, "session_token": TOKEN, "token_type": 0})
    assert (await flow.async_step_import_session({"session_json": raw}))["errors"]["base"] == reason


async def test_finish_no_gates_and_successful_same_account_reauth(flow):
    flow._client.get_gates.return_value = []
    assert (await flow._finish(AppSession(PHONE, TOKEN)))["reason"] == "no_gates"
    flow._client.get_gates.return_value = [GATE]
    flow.context = {"source": "reauth"}
    flow._get_reauth_entry = MagicMock(return_value=SimpleNamespace(unique_id=PHONE))
    flow._abort_if_unique_id_mismatch = MagicMock()
    flow.async_update_reload_and_abort = MagicMock(
        return_value={"type": "abort", "reason": "reauth_successful"}
    )
    raw = json.dumps({"phone": PHONE, "session_token": TOKEN, "token_type": 0})
    assert (await flow.async_step_import_session({"session_json": raw}))["reason"] == "reauth_successful"
    flow._abort_if_unique_id_mismatch.assert_called_once()


@pytest.mark.parametrize(
    "error,reason",
    [
        (ValueError, "invalid_phone"),
        (RateLimited, "rate_limited"),
        (CannotConnect, "cannot_connect"),
        (PalGateError, "request_failed"),
        (AppVerificationRequired, "official_app_required"),
    ],
)
async def test_sms_errors(flow, error, reason):
    flow._client.request_sms.side_effect = error()
    result = await flow.async_step_sms({"phone": PHONE, "country": "il"})
    assert result.get("reason") == reason if result["type"] == "abort" else result["errors"]["base"] == reason


async def test_sms_form_success_and_reauth_restriction(flow):
    assert (await flow.async_step_sms())["step_id"] == "sms"
    assert (await flow.async_step_sms({"phone": PHONE, "country": "il"}))["step_id"] == "code"
    assert (await flow.async_step_code({"code": "12345"}))["type"] == "create_entry"
    flow.context = {"source": "reauth"}
    flow._get_reauth_entry = MagicMock(return_value=SimpleNamespace(unique_id="972500000001"))
    assert (await flow.async_step_sms({"phone": PHONE, "country": "IL"}))["reason"] == "wrong_account"
    flow._get_reauth_entry.return_value.unique_id = PHONE
    assert (await flow.async_step_sms({"phone": PHONE, "country": "IL"}))["step_id"] == "code"


@pytest.mark.parametrize(
    "error,reason",
    [
        (ValueError, "invalid_code"),
        (InvalidAuth, "invalid_code"),
        (RateLimited, "rate_limited"),
        (CannotConnect, "cannot_connect"),
        (PalGateError, "request_failed"),
    ],
)
async def test_code_errors(flow, error, reason):
    flow._challenge = LoginChallenge(PHONE, "IL", "test", TOKEN)
    flow._client.verify_sms.side_effect = error()
    assert (await flow.async_step_code({"code": "12345"}))["errors"]["base"] == reason


@pytest.mark.parametrize(
    "error,expected", [(InvalidAuth, ConfigEntryAuthFailed), (CannotConnect, ConfigEntryNotReady)]
)
async def test_setup_translates_sanitized_errors(monkeypatch, error, expected):
    monkeypatch.setattr(palgate_app, "async_get_clientsession", lambda _: None)
    monkeypatch.setattr(palgate_app.PalGateClient, "sync_clock", AsyncMock(side_effect=error()))
    with pytest.raises(expected):
        await palgate_app.async_setup_entry(
            MagicMock(), SimpleNamespace(data={"phone": PHONE, "session_token": TOKEN})
        )


async def test_setup_and_platform_entity_counts(monkeypatch):
    setup = AsyncMock()
    monkeypatch.setattr(palgate_app, "async_setup_frontend", setup)
    assert await palgate_app.async_setup(MagicMock(), {})
    setup.assert_awaited_once()
    entry = SimpleNamespace(runtime_data=SimpleNamespace(gates=[GATE], coordinator=MagicMock()))
    for platform, count in [(button, 1), (cover, 1), (sensor, 4)]:
        add = MagicMock()
        await platform.async_setup_entry(MagicMock(), entry, add)
        assert len(list(add.call_args.args[0])) == count
