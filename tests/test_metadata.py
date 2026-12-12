"""Synthetic metadata and permission changes; every HTTP request is mocked."""

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
from aioresponses import aioresponses
from homeassistant.components.cover import CoverEntityFeature
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError

from custom_components.palgate_app import binary_sensor, sensor
from custom_components.palgate_app.binary_sensor import PalGateMetadataBinarySensor
from custom_components.palgate_app.button import PalGateButton
from custom_components.palgate_app.client import BASE_URL, AppSession, Gate, NearbyOnly, PalGateClient
from custom_components.palgate_app.const import EVENT_COMMAND_RESULT
from custom_components.palgate_app.coordinator import PalGateMetadataCoordinator
from custom_components.palgate_app.cover import PalGateCover
from custom_components.palgate_app.sensor import PalGateOutputSensor, PalGateSimSensor

GATE = Gate("TEST_A", 1, "Synthetic gate")
EXPIRY = datetime(2030, 6, 1, tzinfo=UTC)


@pytest.fixture
async def client():
    async with aiohttp.ClientSession() as http:
        yield PalGateClient(http, AppSession("972500000000", "01" * 16))


def entry_for(gates):
    return SimpleNamespace(
        runtime_data=SimpleNamespace(
            gates=gates,
            client=SimpleNamespace(open_gate=AsyncMock()),
            coordinator=SimpleNamespace(data=gates, last_update_success=True),
        ),
        async_start_reauth=MagicMock(),
    )


async def read_gate(client, **fields):
    with aioresponses() as mock:
        mock.get(
            f"{BASE_URL}/devices", payload={"devices": [{"id": GATE.device_id, "output1": True, **fields}]}
        )
        gates = await client.get_gates()
        assert len(mock.requests) == 1
        assert all(method == "GET" and str(url).endswith("/devices") for method, url in mock.requests)
        return gates[0]


async def test_metadata_uses_existing_listing_without_collecting_private_fields(client):
    gate = await read_gate(
        client,
        simStatus="activated",
        validUntil="2030-06-01T02:00:00+02:00",
        localOnly=False,
        output1Latch=True,
        output1LatchStatus=False,
        key="private fixture",
        address="private fixture",
        firstname="private fixture",
        startDate="private fixture",
        groupId="private fixture",
        signalLevel=99,
    )
    assert gate.sim_status == "active"
    assert gate.sim_expires_at == EXPIRY
    assert gate.sim_expires_at.tzinfo is UTC
    assert gate.local_only is False
    assert gate.latch_allowed is True
    assert gate.latch_active is False
    for name in ["key", "address", "firstname", "startDate", "groupId", "signalLevel"]:
        assert not hasattr(gate, name)


@pytest.mark.parametrize(
    "value,expected",
    [
        ("activated", "active"),
        ("expired", "not_reported_active"),
        ("new_status", "not_reported_active"),
        ("", None),
        (None, None),
        (False, None),
        (1, None),
        ({}, None),
        ([], None),
        ("ACTIVATED", None),
        ("untrusted free text", None),
        ("x" * 33, None),
    ],
)
async def test_sim_state_never_exposes_raw_text_or_claims_connectivity(client, value, expected):
    gate = await read_gate(client, simStatus=value)
    assert gate.sim_status == expected


@pytest.mark.parametrize(
    "value,expected",
    [
        (True, True),
        (False, False),
        (None, None),
        (0, None),
        (1, None),
        ("true", None),
        ({}, None),
        ([], None),
    ],
)
async def test_permissions_and_relay_state_require_literal_booleans(client, value, expected):
    gate = await read_gate(
        client, localOnly=value, output1Latch=value, output1LatchStatus=value, output1Disabled=value
    )
    assert gate.local_only is expected
    assert gate.latch_allowed is expected
    assert gate.latch_active is expected
    assert gate.output_disabled is expected


@pytest.mark.parametrize(
    "value",
    [
        None,
        False,
        123,
        [],
        {},
        "",
        "private fixture",
        "x" * 65,
        "2030-06-01",
        "2030-06-01T00:00:00",
        "2030-02-30T00:00:00Z",
        "0001-01-01T00:00:00+23:00",
    ],
)
async def test_invalid_expiry_stays_unknown_without_aborting_discovery(client, value):
    gate = await read_gate(client, validUntil=value)
    assert gate.sim_expires_at is None


async def test_valid_expiry_normalizes_utc_and_preserves_past_dates(client):
    gate = await read_gate(client, validUntil="2020-01-01T00:00:00.000Z")
    assert gate.sim_expires_at == datetime(2020, 1, 1, tzinfo=UTC)


async def test_missing_optional_fields_are_not_reported_as_disabled(client):
    gate = await read_gate(client)
    assert gate.local_only is gate.sim_status is gate.sim_expires_at is None
    assert gate.latch_allowed is gate.latch_active is None


async def test_controller_diagnostics_are_not_duplicated_for_multiple_outputs():
    gates = [GATE, replace(GATE, output=2), replace(GATE, device_id="TEST_B")]
    entry = entry_for(gates)
    add_sensors, add_binary = MagicMock(), MagicMock()
    await sensor.async_setup_entry(MagicMock(), entry, add_sensors)
    await binary_sensor.async_setup_entry(MagicMock(), entry, add_binary)
    sensors = list(add_sensors.call_args.args[0])
    binaries = list(add_binary.call_args.args[0])
    assert len(sensors) == 16  # Four existing per output; two SIM entities per controller.
    assert len(binaries) == 5  # One per output and one proximity restriction per controller.
    entities = sensors + binaries
    assert len({entity.unique_id for entity in entities}) == len(entities)
    assert all(entity.entity_category is EntityCategory.DIAGNOSTIC for entity in entities)
    assert {s.unique_id for s in sensors if isinstance(s, PalGateSimSensor)} == {
        "TEST_A_sim_status",
        "TEST_A_sim_expires_at",
        "TEST_B_sim_status",
        "TEST_B_sim_expires_at",
    }
    assert {b.unique_id for b in binaries} == {
        "TEST_A_1_relay_latched",
        "TEST_A_2_relay_latched",
        "TEST_B_1_relay_latched",
        "TEST_A_nearby_only",
        "TEST_B_nearby_only",
    }
    entry.runtime_data.client.open_gate.assert_not_awaited()


def test_controller_metadata_survives_loss_of_the_first_output():
    entry = entry_for([GATE])
    status = PalGateSimSensor(entry, GATE, "status")
    expiry = PalGateSimSensor(entry, GATE, "expires_at")
    nearby = PalGateMetadataBinarySensor(entry, GATE, "nearby_only")
    relay = PalGateMetadataBinarySensor(entry, GATE, "relay_latched")
    control = PalGateCover(entry, GATE)
    entry.runtime_data.coordinator.data = [
        replace(GATE, output=2, sim_status="active", sim_expires_at=EXPIRY, local_only=True)
    ]
    assert status.available and status.native_value == "active"
    assert expiry.available and expiry.native_value == EXPIRY
    assert nearby.available and nearby.is_on is True
    assert not control.available
    assert not relay.available and relay.is_on is None
    assert relay.extra_state_attributes == {"latch_allowed": None}


@pytest.mark.parametrize("latched", [True, False, None])
def test_relay_state_and_permission_do_not_invent_physical_position(latched):
    gate = replace(GATE, latch_active=latched, latch_allowed=False)
    entry = entry_for([gate])
    relay = PalGateMetadataBinarySensor(entry, gate, "relay_latched")
    control = PalGateCover(entry, gate)
    assert relay.is_on is latched
    assert relay.extra_state_attributes == {"latch_allowed": False}
    assert relay.device_class is None
    assert control.is_closed is None
    assert control.supported_features == CoverEntityFeature.OPEN
    assert control.unique_id == f"{GATE.unique_id}_cover"
    assert PalGateButton(entry, gate).unique_id == f"{GATE.unique_id}_pulse"
    assert PalGateOutputSensor(entry, gate).unique_id == f"{GATE.unique_id}_output_status"


def test_unknown_or_failed_metadata_does_not_leave_entities_available():
    entry = entry_for([GATE])
    entities = [
        PalGateCover(entry, GATE),
        PalGateButton(entry, GATE),
        PalGateSimSensor(entry, GATE, "status"),
        PalGateSimSensor(entry, GATE, "expires_at"),
        PalGateMetadataBinarySensor(entry, GATE, "nearby_only"),
    ]
    assert all(e.available for e in entities)
    assert entities[-1].is_on is None
    assert entities[-1].extra_state_attributes is None
    entry.runtime_data.coordinator.last_update_success = False
    assert not any(e.available for e in entities)
    entry.runtime_data.coordinator.data = None
    entry.runtime_data.coordinator.last_update_success = True
    assert not any(e.available for e in entities)
    assert entities[2].native_value is entities[3].native_value is entities[4].is_on is None


@pytest.mark.parametrize(
    "factory",
    [
        PalGateCover,
        PalGateButton,
        PalGateOutputSensor,
        lambda entry, gate: PalGateSimSensor(entry, gate, "status"),
        lambda entry, gate: PalGateSimSensor(entry, gate, "expires_at"),
        lambda entry, gate: PalGateMetadataBinarySensor(entry, gate, "nearby_only"),
        lambda entry, gate: PalGateMetadataBinarySensor(entry, gate, "relay_latched"),
    ],
)
async def test_entities_receive_refreshes_and_unsubscribe_without_fetching_or_actuating(factory):
    entry = entry_for([GATE])
    # Exercise HA's real coordinator/listener lifecycle without scheduling timers.
    entry.pref_disable_polling = True
    entry.async_on_unload = MagicMock()
    client = entry.runtime_data.client
    client.get_gates = AsyncMock()
    coordinator = PalGateMetadataCoordinator(MagicMock(), entry, client)
    coordinator.async_set_updated_data([GATE])
    entry.runtime_data.coordinator = coordinator
    entity = factory(entry, GATE)
    entity.async_write_ha_state = MagicMock()
    cleanup = []
    entity.async_on_remove = cleanup.append
    await entity.async_added_to_hass()
    assert not entity.should_poll
    assert len(cleanup) == 1
    coordinator.async_set_updated_data([replace(GATE, local_only=True, latch_active=True)])
    assert entity.available
    assert entity.async_write_ha_state.call_count == 1
    coordinator.async_set_update_error(ValueError("Synthetic refresh failure"))
    assert not entity.available
    assert entity.async_write_ha_state.call_count == 2
    coordinator.async_set_updated_data([GATE])
    assert entity.available
    assert entity.async_write_ha_state.call_count == 3
    cleanup.pop()()
    coordinator.async_set_updated_data([])
    assert entity.async_write_ha_state.call_count == 3
    client.get_gates.assert_not_awaited()
    client.open_gate.assert_not_awaited()


@pytest.mark.parametrize("entity_type", [PalGateCover, PalGateButton])
@pytest.mark.parametrize(
    "change,reason", [("revoked", "permission_denied"), ("failed", "metadata_unavailable")]
)
async def test_blocked_controls_never_send_and_still_record_the_attempt(entity_type, change, reason):
    entry = entry_for([GATE])
    entity = entity_type(entry, GATE)
    entity.hass = MagicMock()
    entity.entity_id = "cover.synthetic" if entity_type is PalGateCover else "button.synthetic"
    if change == "revoked":
        entry.runtime_data.coordinator.data = []
    else:
        entry.runtime_data.coordinator.last_update_success = False
    with pytest.raises(HomeAssistantError):
        await (entity.async_open_cover() if entity_type is PalGateCover else entity.async_press())
    entry.runtime_data.client.open_gate.assert_not_awaited()
    event = entity.hass.bus.async_fire.call_args
    assert event.args[0] == EVENT_COMMAND_RESULT
    assert event.args[1]["reason"] == reason
    assert event.args[1]["confirmed"] is None
    assert len(entity.hass.bus.async_fire.call_args_list) == 2


@pytest.mark.parametrize("entity_type", [PalGateCover, PalGateButton])
async def test_current_nearby_only_permission_prevents_a_cloud_command(client, entity_type):
    entry = entry_for([GATE])
    entry.runtime_data.client = client
    entity = entity_type(entry, GATE)
    entity.hass = MagicMock()
    entity.entity_id = "cover.synthetic" if entity_type is PalGateCover else "button.synthetic"
    entry.runtime_data.coordinator.data = [replace(GATE, local_only=True)]
    client._request = AsyncMock()
    with pytest.raises(HomeAssistantError, match="פתיחה מרחוק אינה מורשית"):
        await (entity.async_open_cover() if entity_type is PalGateCover else entity.async_press())
    client._request.assert_not_awaited()
    assert entity.hass.bus.async_fire.call_args.args[1]["reason"] == "nearby_only"
    entry.runtime_data.coordinator.data = [replace(GATE, local_only=False)]
    client._request.return_value = {"confirmed": True}
    await (entity.async_open_cover() if entity_type is PalGateCover else entity.async_press())
    client._request.assert_awaited_once()


async def test_client_honors_nearby_only_even_without_home_assistant(client):
    client._request = AsyncMock()
    with pytest.raises(NearbyOnly):
        await client.open_gate(replace(GATE, local_only=True))
    client._request.assert_not_awaited()


def test_new_entities_have_matching_english_and_hebrew_translations():
    root = Path(sensor.__file__).parent
    source = json.loads((root / "strings.json").read_text())["entity"]
    for name in ["en", "he"]:
        translated = json.loads((root / f"translations/{name}.json").read_text())["entity"]
        for platform, keys in {
            "sensor": ["sim_status", "sim_expires_at"],
            "binary_sensor": ["nearby_only", "relay_latched"],
        }.items():
            for key in keys:
                assert translated[platform][key]["name"]
                assert set(translated[platform][key].get("state", {})) == set(
                    source[platform][key].get("state", {})
                )
