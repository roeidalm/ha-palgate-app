import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components.cover import CoverEntityFeature
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError

from custom_components.palgate_app import async_setup_entry, async_unload_entry
from custom_components.palgate_app.client import Gate, InvalidAuth
from custom_components.palgate_app.config_flow import PalGateAppConfigFlow
from custom_components.palgate_app.cover import PalGateCover

PHONE = "972500000000"
TOKEN = "000102030405060708090A0B0C0D0E0F"


def flow():
    result = PalGateAppConfigFlow()
    result.flow_id = "test"
    result.hass = SimpleNamespace(config_entries=MagicMock())
    result.async_set_unique_id = AsyncMock()
    result._abort_if_unique_id_configured = MagicMock()
    result._client = SimpleNamespace(
        credentials=None,
        sync_clock=AsyncMock(),
        get_gates=AsyncMock(return_value=[Gate("4G123456789", 1, "Test")]),
    )
    return result


async def test_import_persists_only_session_and_phone():
    instance = flow()
    result = await instance.async_step_import_session(
        {"session_json": json.dumps({"phone": PHONE, "session_token": TOKEN, "token_type": 0})}
    )
    assert result["type"] == "create_entry"
    assert result["data"] == {"phone": PHONE, "session_token": TOKEN}
    instance._client.get_gates.assert_awaited_once()


@pytest.mark.parametrize("content", [None, "{", "x" * 16385])
async def test_uploaded_session_is_removed_after_processing(tmp_path, content):
    from homeassistant.components.file_upload import FileUploadData

    instance = flow()
    file_id = "11111111-1111-1111-1111-111111111111"
    folder = tmp_path / file_id
    folder.mkdir()
    upload = folder / "session.json"
    upload.write_text(
        content
        if content is not None
        else json.dumps({"phone": PHONE, "session_token": TOKEN, "token_type": 0})
    )
    uploads = FileUploadData(tmp_path, {file_id: upload.name})
    instance.hass.data = {"file_upload": uploads}
    instance.hass.async_add_executor_job = AsyncMock(side_effect=lambda fn, *args: fn(*args))
    result = await instance.async_step_import_file({"session_file": file_id})
    assert not folder.exists()
    assert not uploads.files
    if content is None:
        assert result["type"] == "create_entry"
        assert result["data"] == {"phone": PHONE, "session_token": TOKEN}
    else:
        assert result["step_id"] == "import_file"
        assert result["errors"]["base"] == "invalid_session"
        instance._client.get_gates.assert_not_awaited()


async def test_unknown_upload_does_not_read_files_or_call_api():
    instance = flow()
    instance.hass.data = {}
    instance.hass.async_add_executor_job = AsyncMock(side_effect=lambda fn, *args: fn(*args))
    result = await instance.async_step_import_file({"session_file": "unknown"})
    assert result["errors"]["base"] == "invalid_session"
    instance._client.get_gates.assert_not_awaited()


async def test_linked_device_token_is_not_imported():
    instance = flow()
    result = await instance.async_step_import_session(
        {"session_json": json.dumps({"phone": PHONE, "session_token": TOKEN, "token_type": 1})}
    )
    assert result["errors"]["base"] == "invalid_session"
    instance._client.get_gates.assert_not_awaited()


async def test_reauth_cannot_change_account():
    instance = flow()
    instance.context = {"source": "reauth"}
    instance._get_reauth_entry = MagicMock(return_value=SimpleNamespace(unique_id="972500000001"))
    result = await instance.async_step_import_session(
        {"session_json": json.dumps({"phone": PHONE, "session_token": TOKEN, "token_type": 0})}
    )
    assert result["reason"] == "wrong_account"
    instance._client.get_gates.assert_not_awaited()


async def test_cover_has_no_invented_position_and_no_close():
    entry = SimpleNamespace(
        runtime_data=SimpleNamespace(
            client=SimpleNamespace(open_gate=AsyncMock()),
            coordinator=SimpleNamespace(data=[Gate("4G123456789", 1, "Gate")], last_update_success=True),
        )
    )
    gate = PalGateCover(entry, Gate("4G123456789", 1, "Gate"))
    gate.hass = MagicMock()
    assert gate.is_closed is None
    assert gate.supported_features == CoverEntityFeature.OPEN
    await gate.async_open_cover()
    entry.runtime_data.client.open_gate.assert_awaited_once()


async def test_action_auth_failure_starts_reauth():
    entry = SimpleNamespace(
        runtime_data=SimpleNamespace(
            client=SimpleNamespace(open_gate=AsyncMock(side_effect=InvalidAuth())),
            coordinator=SimpleNamespace(data=[Gate("4G123456789", 1, "Gate")], last_update_success=True),
        ),
        async_start_reauth=MagicMock(),
    )
    gate = PalGateCover(entry, Gate("4G123456789", 1, "Gate"))
    gate.hass = MagicMock()
    with pytest.raises(HomeAssistantError):
        await gate.async_open_cover()
    entry.async_start_reauth.assert_called_once()


async def test_bad_stored_credentials_request_reauth():
    with pytest.raises(ConfigEntryAuthFailed):
        await async_setup_entry(
            MagicMock(), SimpleNamespace(data={"phone": PHONE, "session_token": "invalid"})
        )


async def test_restart_restores_session_without_sms(monkeypatch):
    import aiohttp
    from aioresponses import aioresponses

    from custom_components.palgate_app.client import BASE_URL

    entry = SimpleNamespace(data={"phone": PHONE, "session_token": TOKEN}, async_on_unload=MagicMock())
    hass = SimpleNamespace(
        config_entries=SimpleNamespace(
            async_forward_entry_setups=AsyncMock(),
            async_unload_platforms=AsyncMock(return_value=True),
        )
    )
    async with aiohttp.ClientSession() as http:
        monkeypatch.setattr("custom_components.palgate_app.async_get_clientsession", lambda hass: http)
        with aioresponses() as mock:
            mock.get(f"{BASE_URL}/un/ts?uid={PHONE}", payload={"ts": 1700000000})
            mock.get(
                f"{BASE_URL}/devices",
                payload={
                    "devices": [
                        {
                            "id": "4G123456789",
                            "output1": True,
                        }
                    ]
                },
            )
            assert await async_setup_entry(hass, entry)
            assert len(entry.runtime_data.gates) == 1
            assert all(method == "GET" for method, url in mock.requests)
            assert len(mock.requests) == 2
            assert await async_unload_entry(hass, entry)
