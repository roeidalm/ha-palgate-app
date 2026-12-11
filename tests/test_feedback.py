"""No physical commands: exercise feedback permissions and read-only sensors."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components.sensor import RestoreSensor, SensorExtraStoredData
from homeassistant.core import Context, Event, ServiceCall
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.palgate_app.client import Gate, InvalidAuth, PalGateError
from custom_components.palgate_app.const import EVENT_COMMAND_RESULT, EVENT_FEEDBACK_PREVIEW, VERSION
from custom_components.palgate_app.coordinator import PalGateMetadataCoordinator
from custom_components.palgate_app.frontend import (
    async_preview_feedback,
    async_setup_frontend,
    websocket_subscribe_results,
)
from custom_components.palgate_app.sensor import PalGateCommandSensor, PalGateOutputSensor

GATE = Gate("4G123456789", 1, "Test gate", model="Test model", firmware="1.2", output_disabled=False)


@pytest.mark.parametrize(
    "actor,confirmed,permission,expected",
    [
        ("self", True, True, 1),
        ("other", True, True, 0),
        (None, True, True, 0),
        ("self", False, True, 0),
        ("self", None, True, 0),
        ("self", True, False, 0),
    ],
)
def test_success_subscription_filters_actor_and_entity_permission(actor, confirmed, permission, expected):
    hass = MagicMock()
    connection = MagicMock()
    connection.user.id = "self"
    connection.user.permissions.check_entity.return_value = permission
    websocket_subscribe_results(hass, connection, {"id": 1, "type": "palgate_app/subscribe_results"})
    callback = hass.bus.async_listen.call_args.args[1]
    callback(
        Event(
            EVENT_COMMAND_RESULT,
            {
                "entity_id": "cover.test_gate",
                "confirmed": confirmed,
                "message": "פקודת הפתיחה אושרה בהצלחה",
                "gate_key": GATE.unique_id,
            },
            context=Context(user_id=actor),
        )
    )
    assert connection.send_event.call_count == expected
    connection.send_result.assert_called_once_with(1)
    if expected:
        assert set(connection.send_event.call_args.args[1]) == {"entity_id", "confirmed", "message"}


async def test_only_static_frontend_files_are_served(monkeypatch):
    hass = MagicMock()
    hass.http.async_register_static_paths = AsyncMock()
    register = MagicMock()
    extra_js = MagicMock()
    monkeypatch.setattr(
        "custom_components.palgate_app.frontend.websocket_api.async_register_command", register
    )
    monkeypatch.setattr("custom_components.palgate_app.frontend.frontend.add_extra_js_url", extra_js)
    await async_setup_frontend(hass)
    paths = hass.http.async_register_static_paths.call_args.args[0]
    assert len(paths) == 1
    assert paths[0].path.endswith("/palgate_app/static")
    assert extra_js.call_args.args[1].endswith(f"notifications.mjs?v={VERSION}")
    register.assert_called_once()
    preview = MagicMock()
    monkeypatch.setattr("custom_components.palgate_app.frontend.async_preview_feedback", preview)
    service_callback = hass.services.async_register.call_args.args[2]
    call = MagicMock()
    service_callback(call)
    preview.assert_called_once_with(hass, call)


def test_command_sensors_follow_only_their_own_output_and_preserve_unknown_position():
    entry = SimpleNamespace()
    event = Event(
        EVENT_COMMAND_RESULT,
        {
            "gate_key": GATE.unique_id,
            "message": "אושרה",
            "duration_ms": 318,
            "attempted_at": "2026-01-01T12:00:00+00:00",
        },
    )
    expected = {"result": "אושרה", "time": datetime(2026, 1, 1, 12, tzinfo=UTC), "duration": 318}
    for key, value in expected.items():
        sensor = PalGateCommandSensor(entry, GATE, key)
        sensor.async_write_ha_state = MagicMock()
        assert sensor.native_value is None
        sensor._handle_command(Event(EVENT_COMMAND_RESULT, {"gate_key": "other_output"}))
        sensor.async_write_ha_state.assert_not_called()
        sensor._handle_command(event)
        assert sensor.native_value == value
        sensor.async_write_ha_state.assert_called_once()


@pytest.mark.parametrize("disabled,expected", [(True, "מושבתת"), (False, "פעילה"), (None, None)])
def test_output_configuration_is_not_a_physical_position(disabled, expected):
    coordinator = SimpleNamespace(
        data=[Gate(GATE.device_id, 1, GATE.name, output_disabled=disabled)], last_update_success=True
    )
    entry = SimpleNamespace(runtime_data=SimpleNamespace(coordinator=coordinator))
    sensor = PalGateOutputSensor(entry, GATE)
    assert sensor.available
    assert sensor.native_value == expected
    coordinator.data = []
    assert not sensor.available
    assert sensor.native_value is None


@pytest.mark.parametrize(
    "error,expected", [(InvalidAuth(), ConfigEntryAuthFailed), (PalGateError(), UpdateFailed)]
)
async def test_metadata_errors_are_sanitized_and_auth_requests_reauth(error, expected):
    client = SimpleNamespace(get_gates=AsyncMock(side_effect=error))
    coordinator = PalGateMetadataCoordinator(MagicMock(), MagicMock(), client)
    with pytest.raises(expected):
        await coordinator._async_update_data()
    client.get_gates.assert_awaited_once()


@pytest.mark.parametrize(
    "key,value", [("result", "אושרה"), ("time", datetime(2026, 1, 1, tzinfo=UTC)), ("duration", 318)]
)
async def test_command_sensor_restores_last_value_and_subscribes(monkeypatch, key, value):
    monkeypatch.setattr(RestoreSensor, "async_added_to_hass", AsyncMock())
    sensor = PalGateCommandSensor(SimpleNamespace(), GATE, key)
    sensor.hass = MagicMock()
    sensor.async_get_last_sensor_data = AsyncMock(return_value=SensorExtraStoredData(value, None))
    await sensor.async_added_to_hass()
    assert sensor.native_value == value
    assert sensor.hass.bus.async_listen.call_args.args[0] == EVENT_COMMAND_RESULT


@pytest.mark.parametrize("result", ["success", "failure"])
def test_preview_never_emits_a_command_result_or_actuates_anything(monkeypatch, result):
    hass = MagicMock()
    registry = MagicMock()
    registry.async_get.return_value = SimpleNamespace(platform="palgate_app")
    monkeypatch.setattr("custom_components.palgate_app.frontend.er.async_get", lambda hass: registry)
    call = ServiceCall(
        hass,
        "palgate_app",
        "test_feedback",
        {"entity_id": "cover.test_gate", "result": result},
        context=Context(user_id="self"),
    )
    if result == "failure":
        with pytest.raises(HomeAssistantError, match="בדיקה בלבד"):
            async_preview_feedback(hass, call)
        hass.bus.async_fire.assert_not_called()
    else:
        async_preview_feedback(hass, call)
        assert hass.bus.async_fire.call_args.args[0] == EVENT_FEEDBACK_PREVIEW
        assert "בדיקה בלבד" in hass.bus.async_fire.call_args.args[1]["message"]
    hass.services.async_call.assert_not_called()


def test_preview_rejects_other_integrations(monkeypatch):
    hass = MagicMock()
    registry = MagicMock()
    registry.async_get.return_value = SimpleNamespace(platform="other")
    monkeypatch.setattr("custom_components.palgate_app.frontend.er.async_get", lambda hass: registry)
    with pytest.raises(HomeAssistantError):
        async_preview_feedback(
            hass,
            ServiceCall(
                hass, "palgate_app", "test_feedback", {"entity_id": "cover.other", "result": "success"}
            ),
        )
    hass.bus.async_fire.assert_not_called()


def test_unsubscribe_removes_both_result_and_preview_listeners():
    hass, connection = MagicMock(), MagicMock()
    removers = [MagicMock(), MagicMock()]
    hass.bus.async_listen.side_effect = removers
    websocket_subscribe_results(hass, connection, {"id": 1})
    connection.subscriptions.__setitem__.call_args.args[1]()
    for remove in removers:
        remove.assert_called_once_with()


async def test_new_sensor_without_restored_history_remains_unknown(monkeypatch):
    monkeypatch.setattr(RestoreSensor, "async_added_to_hass", AsyncMock())
    sensor = PalGateCommandSensor(SimpleNamespace(), GATE, "result")
    sensor.hass = MagicMock()
    sensor.async_get_last_sensor_data = AsyncMock(return_value=None)
    await sensor.async_added_to_hass()
    assert sensor.native_value is None
