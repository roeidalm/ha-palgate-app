"""Use an authenticated PalGate app session in Home Assistant."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .client import AppSession, CannotConnect, Gate, InvalidAuth, PalGateClient, PalGateError
from .const import CONF_PHONE, CONF_SESSION_TOKEN
from .coordinator import PalGateMetadataCoordinator
from .frontend import async_setup_frontend

PLATFORMS = [Platform.COVER, Platform.BUTTON, Platform.SENSOR, Platform.BINARY_SENSOR]


@dataclass(repr=False)
class PalGateRuntime:
    client: PalGateClient
    gates: list[Gate]
    coordinator: PalGateMetadataCoordinator


type PalGateConfigEntry = ConfigEntry[PalGateRuntime]


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    await async_setup_frontend(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: PalGateConfigEntry) -> bool:
    """Restore a saved app session, without re-registering or requesting SMS."""
    try:
        credentials = AppSession(entry.data[CONF_PHONE], entry.data[CONF_SESSION_TOKEN])
    except (KeyError, TypeError, ValueError) as exc:
        raise ConfigEntryAuthFailed("Import a valid PalGate app session") from exc
    client = PalGateClient(async_get_clientsession(hass), credentials)
    try:
        await client.sync_clock(credentials.phone)
        gates = await client.get_gates()
    except InvalidAuth as exc:
        raise ConfigEntryAuthFailed("Sign in to PalGate again") from exc
    except (CannotConnect, PalGateError) as exc:
        raise ConfigEntryNotReady("Could not load PalGate gates") from exc
    coordinator = PalGateMetadataCoordinator(hass, entry, client)
    coordinator.async_set_updated_data(gates)
    entry.runtime_data = PalGateRuntime(client, gates, coordinator)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: PalGateConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
