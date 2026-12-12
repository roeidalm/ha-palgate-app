"""Readable last-command diagnostics and read-only output configuration."""

from datetime import datetime

from homeassistant.components.sensor import RestoreSensor, SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import Event, callback

from .const import EVENT_COMMAND_RESULT
from .entity import PalGateCoordinatorEntity, PalGateEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    entities = []
    controllers = set()
    for gate in entry.runtime_data.gates:
        entities.extend(PalGateCommandSensor(entry, gate, key) for key in ("result", "time", "duration"))
        entities.append(PalGateOutputSensor(entry, gate))
        if gate.device_id not in controllers:
            controllers.add(gate.device_id)
            entities.extend(PalGateSimSensor(entry, gate, key) for key in ("status", "expires_at"))
    async_add_entities(entities)


class PalGateCommandSensor(PalGateEntity, RestoreSensor):
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry, gate, key: str) -> None:
        super().__init__(entry, gate)
        self._key = key
        self._attr_unique_id = f"{gate.unique_id}_last_command_{key}"
        self._attr_name = {
            "result": "תוצאת הפעולה האחרונה",
            "time": "מועד הפעולה האחרונה",
            "duration": "זמן התגובה האחרון",
        }[key]
        self._attr_icon = {
            "result": "mdi:message-check",
            "time": "mdi:clock-outline",
            "duration": "mdi:timer-outline",
        }[key]
        self._attr_native_value = None
        if key == "time":
            self._attr_device_class = SensorDeviceClass.TIMESTAMP
        elif key == "duration":
            self._attr_device_class = SensorDeviceClass.DURATION
            self._attr_native_unit_of_measurement = UnitOfTime.MILLISECONDS

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (restored := await self.async_get_last_sensor_data()) is not None:
            self._attr_native_value = restored.native_value
        self.async_on_remove(self.hass.bus.async_listen(EVENT_COMMAND_RESULT, self._handle_command))

    @callback
    def _handle_command(self, event: Event) -> None:
        if event.data.get("gate_key") != self._gate.unique_id:
            return
        if self._key == "result":
            self._attr_native_value = event.data["message"]
        elif self._key == "time":
            self._attr_native_value = datetime.fromisoformat(event.data["attempted_at"])
        else:
            self._attr_native_value = event.data["duration_ms"]
        self.async_write_ha_state()


class PalGateOutputSensor(PalGateCoordinatorEntity, SensorEntity):
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_name = "מצב היציאה בבקר"
    _attr_icon = "mdi:electric-switch"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["פעילה", "מושבתת"]

    def __init__(self, entry, gate) -> None:
        super().__init__(entry, gate)
        self._attr_unique_id = f"{gate.unique_id}_output_status"

    @property
    def native_value(self) -> str | None:
        gate = self._current_gate()
        if gate is None or gate.output_disabled is None:
            return None
        return "מושבתת" if gate.output_disabled else "פעילה"


class PalGateSimSensor(PalGateCoordinatorEntity, SensorEntity):
    """SIM subscription data shared by every permitted output of a controller."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry, gate, key: str) -> None:
        super().__init__(entry, gate, per_controller=True)
        self._key = key
        self._attr_unique_id = f"{gate.device_id}_sim_{key}"
        self._attr_translation_key = f"sim_{key}"
        self._attr_icon = "mdi:sim" if key == "status" else "mdi:calendar-clock"
        if key == "status":
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_options = ["active", "not_reported_active"]
        else:
            self._attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self) -> str | datetime | None:
        gate = self._current_gate()
        if gate is None:
            return None
        return gate.sim_status if self._key == "status" else gate.sim_expires_at
