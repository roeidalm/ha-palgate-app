"""Common gate identity and explicit pulse operation."""

import logging
import time
from datetime import UTC, datetime
from uuid import uuid4

from homeassistant.components.logbook import async_log_entry
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from . import PalGateConfigEntry
from .client import (
    CannotConnect,
    CommandNotConfirmed,
    CommandThrottled,
    Gate,
    InvalidAuth,
    PalGateError,
    PermissionDenied,
    RateLimited,
    RequestTimedOut,
)
from .const import DOMAIN, EVENT_COMMAND_RESULT

_LOGGER = logging.getLogger(__name__)
# Short user-facing outcomes. Activity already displays the local event time;
# request identifiers and diagnostic fields belong in the system log only.
_ACTIVITY_MESSAGES = {
    "confirmed": "פקודת הפתיחה אושרה בהצלחה",
    "invalid_auth": "ההתחברות ל־PalGate פגה. יש להתחבר מחדש",
    "group_violation": "הפתיחה לא אושרה בגלל מגבלת הרשאה בקבוצה",
    "timer_event": "לא התקבל אישור לפתיחה מ־PalGate",
    "not_confirmed": "PalGate לא אישר את פקודת הפתיחה",
    "invalid_confirmation": "לא התקבל אישור תקין לפתיחה מ־PalGate",
    "local_throttle": "לחיצה חוזרת נחסמה. לא נשלחה פקודה נוספת",
    "rate_limited": "בוצעו יותר מדי בקשות. יש להמתין לפני ניסיון נוסף",
    "permission_denied": "אין לחשבון הרשאה לפתוח את השער",
    "timeout": "לא התקבלה תשובה בזמן. לא ניתן לדעת אם פקודת הפתיחה בוצעה",
    "network_error": "שגיאת תקשורת עם PalGate. לא התקבל אישור לפתיחה",
    "api_error": "PalGate דחה את בקשת הפתיחה",
    "unexpected_error": "אירעה שגיאה. לא התקבל אישור לפתיחה",
    "interrupted": "הבקשה הופסקה. לא התקבל אישור לפתיחה",
}
_FAILURE_MESSAGES = {
    "invalid_auth": "PalGate authentication expired; sign in again",
    "group_violation": "PalGate reported a group restriction",
    "timer_event": "PalGate reported a timer event without command confirmation",
    "not_confirmed": "PalGate did not confirm the command; physical outcome is unknown",
    "invalid_confirmation": "PalGate returned no valid confirmation; physical outcome is unknown",
    "local_throttle": "Repeated press blocked locally; no additional command was sent",
    "rate_limited": "PalGate rate limit reached; wait before retrying",
    "permission_denied": "PalGate denied this command for the account",
    "timeout": "PalGate request timed out; physical outcome is unknown",
    "network_error": "Could not complete the PalGate request; physical outcome is unknown",
    "api_error": "PalGate rejected the request",
    "unexpected_error": "Unexpected PalGate error; physical outcome is unknown",
    "interrupted": "Command attempt interrupted; physical outcome is unknown",
}


class PalGateEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: PalGateConfigEntry, gate: Gate) -> None:
        self._entry = entry
        self._gate = gate
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, gate.device_id)},
            manufacturer="PAL Electronics",
            model=gate.model or "PalGate controller",
            sw_version=gate.firmware,
            name=gate.name,
        )

    async def _pulse(self) -> None:
        attempt_id = uuid4().hex[:12]
        attempted_at = datetime.now(UTC).isoformat()
        started = time.monotonic()
        reason = "interrupted"
        confirmed: bool | None = None
        try:
            await self._entry.runtime_data.client.open_gate(self._gate)
            confirmed = True
            reason = "confirmed"
        except PalGateError as exc:
            if isinstance(exc, InvalidAuth):
                reason = "invalid_auth"
                self._entry.async_start_reauth(self.hass)
            elif isinstance(exc, CommandNotConfirmed):
                reason = exc.reason
                confirmed = exc.confirmed
            elif isinstance(exc, CommandThrottled):
                reason = "local_throttle"
            elif isinstance(exc, RateLimited):
                reason = "rate_limited"
            elif isinstance(exc, PermissionDenied):
                reason = "permission_denied"
            elif isinstance(exc, RequestTimedOut):
                reason = "timeout"
            elif isinstance(exc, CannotConnect):
                reason = "network_error"
            else:
                reason = "api_error"
            raise HomeAssistantError(_ACTIVITY_MESSAGES[reason]) from None
        except Exception:
            reason = "unexpected_error"
            raise HomeAssistantError(_ACTIVITY_MESSAGES[reason]) from None
        finally:
            duration_ms = round((time.monotonic() - started) * 1000)
            confirmation = "unknown" if confirmed is None else str(confirmed).lower()
            description = (
                "PalGate confirmed the command; physical gate position is not verified"
                if reason == "confirmed"
                else _FAILURE_MESSAGES[reason]
            )
            message = (
                f"{description}; confirmed={confirmation}; reason={reason}; "
                f"attempted_at={attempted_at}; duration_ms={duration_ms}; attempt_id={attempt_id}"
            )
            # Only fixed reason text and local entity identity are logged. Never
            # include credentials, gate names/serials, raw payloads or exceptions.
            _LOGGER.log(
                logging.INFO if confirmed is True else logging.WARNING,
                "PalGate command entity=%s: %s",
                self.entity_id,
                message,
            )
            async_log_entry(
                self.hass,
                "PalGate",
                _ACTIVITY_MESSAGES[reason],
                domain=DOMAIN,
                entity_id=self.entity_id,
                context=self._context,
            )
            self.hass.bus.async_fire(
                EVENT_COMMAND_RESULT,
                {
                    "entity_id": self.entity_id,
                    "gate_key": self._gate.unique_id,
                    "confirmed": confirmed,
                    "reason": reason,
                    "message": _ACTIVITY_MESSAGES[reason],
                    "attempted_at": attempted_at,
                    "duration_ms": duration_ms,
                },
                context=self._context,
            )
