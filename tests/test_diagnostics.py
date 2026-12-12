"""Diagnostics use aggregate facts, with no access to secret or raw state."""

import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.palgate_app.client import Gate
from custom_components.palgate_app.const import VERSION
from custom_components.palgate_app.diagnostics import async_get_config_entry_diagnostics

PRIVATE = "private fixture 972500000000 " + "AB" * 16


class PrivateEntry:
    state = ConfigEntryState.LOADED

    @property
    def data(self):
        raise AssertionError("Diagnostics must never read private config entry data")

    def as_dict(self):
        raise AssertionError("Diagnostics must never serialize a config entry")


def make_entry(error=None):
    entry = PrivateEntry()
    gates = [
        Gate(PRIVATE, 1, PRIVATE, model=PRIVATE, firmware=PRIVATE, local_only=True, latch_active=True),
        Gate(PRIVATE, 2, PRIVATE, latch_allowed=True),
        Gate("TEST_B", 1, PRIVATE),
    ]
    coordinator = SimpleNamespace(
        data=gates,
        last_update_success=error is None,
        last_exception=error,
        update_interval=timedelta(minutes=5),
        raw_response={"session": PRIVATE},
        async_request_refresh=AsyncMock(),
    )
    entry.runtime_data = SimpleNamespace(
        gates=gates,
        coordinator=coordinator,
        client=SimpleNamespace(credentials=PRIVATE, get_gates=AsyncMock()),
    )
    return entry


@pytest.mark.parametrize(
    "error,reason",
    [
        (None, None),
        (ConfigEntryAuthFailed(PRIVATE), "authentication"),
        (UpdateFailed(PRIVATE), "metadata_refresh"),
        (ValueError(PRIVATE), "unexpected"),
    ],
)
async def test_diagnostics_are_allowlisted_and_do_not_fetch_or_actuate(error, reason):
    entry, hass = make_entry(error), MagicMock()
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result == {
        "integration_version": VERSION,
        "loaded": True,
        "metadata": {
            "last_update_success": error is None,
            "last_error": reason,
            "refresh_interval_seconds": 300,
            "controller_count": 2,
            "output_count": 3,
            "nearby_only_outputs": 1,
            "latched_outputs": 1,
            "latch_allowed_outputs": 1,
        },
    }
    assert PRIVATE not in json.dumps(result)
    assert "TEST_B" not in json.dumps(result)
    entry.runtime_data.client.get_gates.assert_not_awaited()
    entry.runtime_data.coordinator.async_request_refresh.assert_not_awaited()
    hass.services.async_call.assert_not_called()


@pytest.mark.parametrize("data", [[], None])
async def test_empty_or_uninitialized_snapshot_is_safe(data):
    entry = make_entry()
    entry.runtime_data.coordinator.data = data
    result = await async_get_config_entry_diagnostics(MagicMock(), entry)
    assert result["metadata"]["controller_count"] == 0
    assert result["metadata"]["output_count"] == 0


@pytest.mark.parametrize("state", [ConfigEntryState.NOT_LOADED, ConfigEntryState.SETUP_ERROR])
async def test_unloaded_entry_does_not_export_retained_runtime(state):
    entry = make_entry()
    entry.state = state
    assert await async_get_config_entry_diagnostics(MagicMock(), entry) == {
        "integration_version": VERSION,
        "loaded": False,
    }


async def test_missing_runtime_is_safe_even_during_entry_startup():
    entry = make_entry()
    del entry.runtime_data
    assert await async_get_config_entry_diagnostics(MagicMock(), entry) == {
        "integration_version": VERSION,
        "loaded": False,
    }
