"""Read-only refresh of metadata already available to the app account."""

import logging
from datetime import timedelta

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import Gate, InvalidAuth, PalGateClient, PalGateError
from .const import DOMAIN


class PalGateMetadataCoordinator(DataUpdateCoordinator[list[Gate]]):
    def __init__(self, hass, entry, client: PalGateClient) -> None:
        super().__init__(
            hass,
            logging.getLogger(__name__),
            name=DOMAIN,
            config_entry=entry,
            update_interval=timedelta(minutes=5),
            always_update=False,
        )
        self.client = client

    async def _async_update_data(self) -> list[Gate]:
        try:
            return await self.client.get_gates()
        except InvalidAuth:
            raise ConfigEntryAuthFailed("Sign in to PalGate again") from None
        except PalGateError:
            raise UpdateFailed("Could not refresh PalGate metadata") from None
