"""Open-only gate control; position is unknown because the API has no sensor."""

from typing import Any

from homeassistant.components.cover import CoverDeviceClass, CoverEntity, CoverEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import PalGateConfigEntry
from .entity import PalGateCoordinatorEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PalGateConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(PalGateCover(entry, gate) for gate in entry.runtime_data.gates)


class PalGateCover(PalGateCoordinatorEntity, CoverEntity):
    _attr_name = None
    _attr_device_class = CoverDeviceClass.GATE
    _attr_supported_features = CoverEntityFeature.OPEN
    _attr_is_closed = None

    def __init__(self, entry, gate) -> None:
        super().__init__(entry, gate)
        self._attr_unique_id = f"{gate.unique_id}_cover"

    async def async_open_cover(self, **kwargs: Any) -> None:
        await self._pulse()
