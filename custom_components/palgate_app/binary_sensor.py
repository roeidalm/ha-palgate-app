"""Read-only proximity restrictions and relay state; never physical gate position."""

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.const import EntityCategory

from .entity import PalGateCoordinatorEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    entities = []
    controllers = set()
    for gate in entry.runtime_data.gates:
        entities.append(PalGateMetadataBinarySensor(entry, gate, "relay_latched"))
        if gate.device_id not in controllers:
            controllers.add(gate.device_id)
            entities.append(PalGateMetadataBinarySensor(entry, gate, "nearby_only"))
    async_add_entities(entities)


class PalGateMetadataBinarySensor(PalGateCoordinatorEntity, BinarySensorEntity):
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry, gate, key: str) -> None:
        super().__init__(entry, gate, per_controller=key == "nearby_only")
        self._key = key
        identifier = gate.device_id if key == "nearby_only" else gate.unique_id
        self._attr_unique_id = f"{identifier}_{key}"
        self._attr_translation_key = key
        self._attr_icon = "mdi:bluetooth" if key == "nearby_only" else "mdi:electric-switch"

    @property
    def is_on(self) -> bool | None:
        gate = self._current_gate()
        if gate is None:
            return None
        return gate.local_only if self._key == "nearby_only" else gate.latch_active

    @property
    def extra_state_attributes(self) -> dict[str, bool | None] | None:
        if self._key != "relay_latched":
            return None
        gate = self._current_gate()
        return {"latch_allowed": gate.latch_allowed if gate is not None else None}
