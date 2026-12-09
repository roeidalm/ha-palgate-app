"""Load native toast feedback and expose only the current user's confirmations."""

from pathlib import Path

import voluptuous as vol
from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.components import frontend, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import Event, HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN, EVENT_COMMAND_RESULT, EVENT_FEEDBACK_PREVIEW, VERSION


async def async_setup_frontend(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, websocket_subscribe_results)
    await hass.http.async_register_static_paths(
        [StaticPathConfig("/palgate_app_static", str(Path(__file__).parent / "static"), True)]
    )
    frontend.add_extra_js_url(hass, f"/palgate_app_static/notifications.mjs?v={VERSION}")

    @callback
    def preview_feedback(call: ServiceCall) -> None:
        async_preview_feedback(hass, call)

    hass.services.async_register(
        DOMAIN,
        "test_feedback",
        preview_feedback,
        schema=vol.Schema(
            {
                vol.Required("entity_id"): cv.entity_id,
                vol.Optional("result", default="success"): vol.In(["success", "failure"]),
            }
        ),
    )


@callback
def async_preview_feedback(hass: HomeAssistant, call: ServiceCall) -> None:
    """Preview UI feedback only: no command, audit entry or sensor update."""
    entity_id = call.data["entity_id"]
    entry = er.async_get(hass).async_get(entity_id)
    if entry is None or entry.platform != DOMAIN:
        raise HomeAssistantError("יש לבחור ישות של PalGate App Session")
    if call.data["result"] == "failure":
        raise HomeAssistantError("בדיקה בלבד — כך תופיע הודעת כישלון. לא נשלחה פקודת פתיחה")
    hass.bus.async_fire(
        EVENT_FEEDBACK_PREVIEW,
        {
            "entity_id": entity_id,
            "confirmed": True,
            "message": "בדיקה בלבד — הודעת ההצלחה מוצגת כראוי. לא נשלחה פקודת פתיחה",
        },
        context=call.context,
    )


@callback
@websocket_api.websocket_command({vol.Required("type"): "palgate_app/subscribe_results"})
def websocket_subscribe_results(hass, connection, msg) -> None:
    """Send success only; normal service errors already produce a native toast."""

    @callback
    def send_result(event: Event) -> None:
        entity_id = event.data.get("entity_id")
        if (
            event.context.user_id != connection.user.id
            or event.data.get("confirmed") is not True
            or not isinstance(entity_id, str)
            or not connection.user.permissions.check_entity(entity_id, POLICY_READ)
        ):
            return
        connection.send_event(
            msg["id"],
            {"entity_id": entity_id, "confirmed": True, "message": event.data["message"]},
        )

    unsubscribers = [
        hass.bus.async_listen(event_type, send_result)
        for event_type in (EVENT_COMMAND_RESULT, EVENT_FEEDBACK_PREVIEW)
    ]

    @callback
    def unsubscribe() -> None:
        for remove_listener in unsubscribers:
            remove_listener()

    connection.subscriptions[msg["id"]] = unsubscribe
    connection.send_result(msg["id"])
