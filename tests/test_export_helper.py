import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts.export_macos_session import decode_value, export_document


def test_only_sms_sessions_are_exported():
    items = [
        {"account": k, "hex": v.encode().hex()}
        for k, v in {
            "userId": "972500000000",
            "tc_e": "01" * 16,
            "tokenType": "0",
        }.items()
    ]
    result = export_document(items)
    assert result["token_type"] == 0
    assert result["session_token"] == "01" * 16
    items[-1]["hex"] = b"1".hex()
    with pytest.raises(ValueError):
        export_document(items)


def test_json_encoded_keychain_scalars():
    assert decode_value(b'"example"') == "example"
    assert decode_value(b"0") == "0"


def test_macos_permission_denial_stops_without_export(monkeypatch, tmp_path, capsys):
    from scripts import export_macos_session as helper

    class PermissionDeniedError(Exception):
        pass

    attach = Mock(side_effect=PermissionDeniedError())
    monkeypatch.setitem(
        sys.modules,
        "frida",
        SimpleNamespace(
            attach=attach,
            PermissionDeniedError=PermissionDeniedError,
        ),
    )
    monkeypatch.setattr(helper.sys, "platform", "darwin")
    output = tmp_path / "session.json"
    monkeypatch.setattr(helper.sys, "argv", ["export", "--pid", "123", "--output", str(output)])

    def run(command, **kwargs):
        if command[0] == "/usr/bin/codesign":
            return SimpleNamespace(stderr="Identifier=com.pal-es.palgate\n")
        return SimpleNamespace(
            stdout="501\n" if command[-1] == "uid=" else "/Example/BlueGate.app/BlueGate\n"
        )

    monkeypatch.setattr(helper.subprocess, "run", run)
    assert helper.main() == 2
    assert not output.exists()
    assert "do not repeat the sudo command" in capsys.readouterr().err
    attach.assert_called_once_with(123)
