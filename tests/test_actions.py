"""Verify command outcomes and their audit trail using only simulated requests."""

import asyncio
import logging
import re
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
from aioresponses import aioresponses
from homeassistant.exceptions import HomeAssistantError

from custom_components.palgate_app.button import PalGateButton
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
from custom_components.palgate_app.cover import PalGateCover

PHONE = "972500000000"
TOKEN = "000102030405060708090A0B0C0D0E0F"
GATE = Gate("4G123456789", 1, "Private gate name")


def make_entity(client, entity_type=PalGateCover):
    entry = SimpleNamespace(runtime_data=SimpleNamespace(client=client), async_start_reauth=MagicMock())
    entity = entity_type(entry, GATE)
    entity.hass = MagicMock()
    entity.entity_id = "cover.test_gate" if entity_type is PalGateCover else "button.test_gate"
    return entry, entity


def activity_data(entity):
    call = entity.hass.bus.async_fire.call_args
    assert call.args[0] == "logbook_entry"
    data = call.args[1]
    assert data["domain"] == "palgate_app"
    assert data["entity_id"] == entity.entity_id
    return data["message"]


def assert_audit(message, reason, confirmation, before, after):
    assert f"reason={reason};" in message
    assert f"confirmed={confirmation};" in message
    timestamp = re.search(r"attempted_at=([^;]+)", message).group(1)
    assert before <= datetime.fromisoformat(timestamp) <= after
    assert datetime.fromisoformat(timestamp).tzinfo is not None
    assert re.search(r"duration_ms=\d+; attempt_id=[0-9a-f]{12}$", message)


@pytest.mark.parametrize("entity_type", [PalGateCover, PalGateButton])
async def test_success_is_logged_to_activity_and_logger_for_each_press(caplog, entity_type):
    caplog.set_level(logging.INFO, logger="custom_components.palgate_app.entity")
    client = SimpleNamespace(open_gate=AsyncMock())
    _, entity = make_entity(client, entity_type)
    action = entity.async_open_cover if entity_type is PalGateCover else entity.async_press
    before = datetime.now(UTC)
    await action()
    first = activity_data(entity)
    await action()
    second = activity_data(entity)
    after = datetime.now(UTC)
    assert first != second
    assert entity.hass.bus.async_fire.call_count == 2
    assert len(caplog.records) == 2
    for message, record in zip((first, second), caplog.records, strict=True):
        assert_audit(message, "confirmed", "true", before, after)
        assert "physical gate position is not verified" in message
        assert message in record.message
        assert record.levelno == logging.INFO
        assert GATE.device_id not in record.message
        assert GATE.name not in record.message


@pytest.mark.parametrize(
    "error,reason,confirmation",
    [
        (InvalidAuth(TOKEN + PHONE), "invalid_auth", "unknown"),
        (CommandNotConfirmed("not_confirmed", False), "not_confirmed", "false"),
        (CommandNotConfirmed("invalid_confirmation"), "invalid_confirmation", "unknown"),
        (CommandNotConfirmed("group_violation", False), "group_violation", "false"),
        (CommandNotConfirmed("timer_event", False), "timer_event", "false"),
        (CommandThrottled(TOKEN + PHONE), "local_throttle", "unknown"),
        (RateLimited(TOKEN + PHONE), "rate_limited", "unknown"),
        (PermissionDenied(TOKEN + PHONE), "permission_denied", "unknown"),
        (RequestTimedOut(TOKEN + PHONE), "timeout", "unknown"),
        (CannotConnect(TOKEN + PHONE), "network_error", "unknown"),
        (PalGateError(TOKEN + PHONE), "api_error", "unknown"),
        (ValueError(TOKEN + PHONE), "unexpected_error", "unknown"),
    ],
)
async def test_failed_press_logs_fixed_reason_and_no_secret(caplog, error, reason, confirmation):
    entry, entity = make_entity(SimpleNamespace(open_gate=AsyncMock(side_effect=error)))
    before = datetime.now(UTC)
    with pytest.raises(HomeAssistantError) as exc:
        await entity.async_open_cover()
    message = activity_data(entity)
    assert_audit(message, reason, confirmation, before, datetime.now(UTC))
    assert entity.hass.bus.async_fire.call_count == 1
    assert len(caplog.records) == 1
    assert caplog.records[0].levelno == logging.WARNING
    assert message in caplog.text
    for secret in (TOKEN, PHONE, GATE.name, GATE.device_id):
        assert secret not in message + caplog.text + str(exc.value)
    if reason == "invalid_auth":
        entry.async_start_reauth.assert_called_once_with(entity.hass)
    else:
        entry.async_start_reauth.assert_not_called()


async def test_http_response_is_classified_and_second_press_is_logged_without_sending(caplog):
    async with aiohttp.ClientSession() as http:
        client = PalGateClient(http, AppSession(PHONE, TOKEN))
        _, entity = make_entity(client)
        with aioresponses() as mock:
            mock.get(
                re.compile(re.escape(BASE_URL) + r"/device/.*/open-gate.*"),
                payload={"confirmed": False, "groupViolation": True, "msg": TOKEN + PHONE},
            )
            with pytest.raises(HomeAssistantError, match="group restriction"):
                await entity.async_open_cover()
            assert "reason=group_violation;" in activity_data(entity)
            with pytest.raises(HomeAssistantError, match="blocked locally"):
                await entity.async_open_cover()
            assert "reason=local_throttle;" in activity_data(entity)
            assert entity.hass.bus.async_fire.call_count == 2
            assert sum(len(v) for v in mock.requests.values()) == 1
    assert TOKEN not in caplog.text
    assert PHONE not in caplog.text


async def test_interrupted_command_keeps_unknown_outcome_and_propagates_cancellation():
    _, entity = make_entity(SimpleNamespace(open_gate=AsyncMock(side_effect=asyncio.CancelledError())))
    with pytest.raises(asyncio.CancelledError):
        await entity.async_open_cover()
    message = activity_data(entity)
    assert "reason=interrupted;" in message
    assert "confirmed=unknown;" in message
    assert entity.hass.bus.async_fire.call_count == 1
