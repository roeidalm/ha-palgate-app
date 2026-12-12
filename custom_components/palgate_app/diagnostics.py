"""Share aggregate technical facts, never configuration, identities or raw responses."""

from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed

from . import PalGateConfigEntry
from .const import VERSION


async def async_get_config_entry_diagnostics(hass, entry: PalGateConfigEntry) -> dict:
    result = {"integration_version": VERSION, "loaded": False}
    if entry.state is not ConfigEntryState.LOADED:
        return result
    runtime = getattr(entry, "runtime_data", None)
    if runtime is None:
        return result
    coordinator = runtime.coordinator
    gates = coordinator.data or []
    error = coordinator.last_exception
    if isinstance(error, ConfigEntryAuthFailed):
        error_reason = "authentication"
    elif isinstance(error, UpdateFailed):
        error_reason = "metadata_refresh"
    else:
        error_reason = "unexpected" if error is not None else None
    result.update(
        loaded=True,
        metadata={
            "last_update_success": coordinator.last_update_success,
            "last_error": error_reason,
            "refresh_interval_seconds": coordinator.update_interval.total_seconds(),
            "controller_count": len({gate.device_id for gate in gates}),
            "output_count": len(gates),
            "nearby_only_outputs": sum(gate.local_only is True for gate in gates),
            "latched_outputs": sum(gate.latch_active is True for gate in gates),
            "latch_allowed_outputs": sum(gate.latch_allowed is True for gate in gates),
        },
    )
    return result
