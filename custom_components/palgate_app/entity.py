"""Common gate identity and explicit pulse operation."""

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from . import PalGateConfigEntry
from .client import Gate, InvalidAuth, PalGateError
from .const import DOMAIN


class PalGateEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: PalGateConfigEntry, gate: Gate) -> None:
        self._entry = entry
        self._gate = gate
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, gate.device_id)},
            manufacturer="PAL Electronics",
            model="PalGate controller",
            name=gate.name,
        )

    async def _pulse(self) -> None:
        try:
            await self._entry.runtime_data.client.open_gate(self._gate)
        except InvalidAuth as exc:
            self._entry.async_start_reauth(self.hass)
            raise HomeAssistantError("PalGate authentication expired; sign in again") from exc
        except PalGateError as exc:
            raise HomeAssistantError(str(exc)) from exc
