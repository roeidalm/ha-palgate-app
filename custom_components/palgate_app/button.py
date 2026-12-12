"""Optional pulse button, disabled by default to avoid duplicate dashboard controls."""

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import PalGateConfigEntry
from .entity import PalGateCoordinatorEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PalGateConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(PalGateButton(entry, gate) for gate in entry.runtime_data.gates)


class PalGateButton(PalGateCoordinatorEntity, ButtonEntity):
    _attr_translation_key = "pulse"
    _attr_entity_registry_enabled_default = False

    def __init__(self, entry, gate) -> None:
        super().__init__(entry, gate)
        self._attr_unique_id = f"{gate.unique_id}_pulse"

    async def async_press(self) -> None:
        await self._pulse()
