"""One-time app-session import or regular SMS sign-in."""

from __future__ import annotations

import json
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.components.file_upload import process_uploaded_file
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    FileSelector,
    FileSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .client import (
    AppSession,
    AppVerificationRequired,
    CannotConnect,
    InvalidAuth,
    LoginChallenge,
    PalGateClient,
    PalGateError,
    RateLimited,
)
from .const import (
    CONF_CODE,
    CONF_COUNTRY,
    CONF_PHONE,
    CONF_SESSION_JSON,
    CONF_SESSION_TOKEN,
    DOMAIN,
)
from .protocol import normalize_phone


def _read_uploaded_session(hass, file_id: str) -> str:
    """Read a small private upload and let Home Assistant remove it afterwards."""
    with process_uploaded_file(hass, file_id) as path:
        if path.stat().st_size > 16384:
            raise ValueError("Session file is too large")
        return path.read_text(encoding="utf-8")


class PalGateAppConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._challenge: LoginChallenge | None = None
        self._client: PalGateClient | None = None

    def _api(self) -> PalGateClient:
        if self._client is None:
            self._client = PalGateClient(async_get_clientsession(self.hass))
        return self._client

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        return self.async_show_menu(step_id="user", menu_options=["import_file", "import_session", "sms"])

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> FlowResult:
        return await self.async_step_user()

    async def _finish(self, credentials: AppSession) -> FlowResult:
        """Verify a credential before persisting it; bind reauth to the same account."""
        api = self._api()
        api.credentials = credentials
        await api.sync_clock(credentials.phone)
        gates = await api.get_gates()
        if not gates:
            return self.async_abort(reason="no_gates")
        await self.async_set_unique_id(credentials.phone)
        data = {CONF_PHONE: credentials.phone, CONF_SESSION_TOKEN: credentials.token}
        if self.source == SOURCE_REAUTH:
            self._abort_if_unique_id_mismatch(reason="wrong_account")
            return self.async_update_reload_and_abort(self._get_reauth_entry(), data_updates=data)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title="PalGate app", data=data)

    async def async_step_import_session(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                raw = user_input[CONF_SESSION_JSON]
                if not isinstance(raw, str) or len(raw.encode("utf-8")) > 16384:
                    raise ValueError("Invalid session document size")
                document = json.loads(raw)
                if (
                    not isinstance(document, dict)
                    or type(document.get("token_type")) is not int
                    or document["token_type"] != 0
                ):
                    raise ValueError("Only an authenticated SMS app session is supported")
                credentials = AppSession(document[CONF_PHONE], document[CONF_SESSION_TOKEN])
                if self.source != SOURCE_REAUTH:
                    await self.async_set_unique_id(credentials.phone)
                    self._abort_if_unique_id_configured()
                elif credentials.phone != self._get_reauth_entry().unique_id:
                    return self.async_abort(reason="wrong_account")
                return await self._finish(credentials)
            except (ValueError, KeyError, TypeError, AttributeError):
                errors["base"] = "invalid_session"
            except InvalidAuth:
                errors["base"] = "invalid_auth"
            except RateLimited:
                errors["base"] = "rate_limited"
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except PalGateError:
                errors["base"] = "request_failed"
        return self.async_show_form(
            step_id="import_session",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SESSION_JSON): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD, multiline=False)
                    ),
                }
            ),
            errors=errors,
        )

    async def async_step_import_file(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                raw = await self.hass.async_add_executor_job(
                    _read_uploaded_session, self.hass, user_input["session_file"]
                )
                result = await self.async_step_import_session({CONF_SESSION_JSON: raw})
                if result["type"] != "form":
                    return result
                errors = result.get("errors", {})
            except (OSError, ValueError, KeyError, TypeError):
                errors["base"] = "invalid_session"
        return self.async_show_form(
            step_id="import_file",
            data_schema=vol.Schema(
                {vol.Required("session_file"): FileSelector(FileSelectorConfig(accept=".json"))}
            ),
            errors=errors,
        )

    async def async_step_sms(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                phone = normalize_phone(user_input[CONF_PHONE])
                if self.source == SOURCE_REAUTH:
                    if phone != self._get_reauth_entry().unique_id:
                        return self.async_abort(reason="wrong_account")
                else:
                    await self.async_set_unique_id(phone)
                    self._abort_if_unique_id_configured()
                self._challenge = await self._api().request_sms(phone, user_input[CONF_COUNTRY].upper())
                return await self.async_step_code()
            except ValueError:
                errors["base"] = "invalid_phone"
            except AppVerificationRequired:
                return self.async_abort(reason="official_app_required")
            except RateLimited:
                errors["base"] = "rate_limited"
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except PalGateError:
                errors["base"] = "request_failed"
        return self.async_show_form(
            step_id="sms",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PHONE): str,
                    vol.Required(CONF_COUNTRY, default="IL"): str,
                    vol.Required("acknowledge_session_replacement", default=False): vol.All(
                        bool, vol.IsTrue()
                    ),
                }
            ),
            errors=errors,
        )

    async def async_step_code(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if self._challenge is None:
            return self.async_abort(reason="challenge_expired")
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                credentials = await self._api().verify_sms(self._challenge, user_input[CONF_CODE])
                return await self._finish(credentials)
            except (ValueError, InvalidAuth):
                errors["base"] = "invalid_code"
            except RateLimited:
                errors["base"] = "rate_limited"
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except PalGateError:
                errors["base"] = "request_failed"
        return self.async_show_form(
            step_id="code",
            data_schema=vol.Schema({vol.Required(CONF_CODE): str}),
            errors=errors,
        )
