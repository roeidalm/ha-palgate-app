"""CLI safety tests use fake Frida objects and never inspect a real process."""

import json
import plistlib
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from scripts import export_android_session as android
from scripts import export_macos_session as macos

DOCUMENT = {"phone": "972500000000", "session_token": "AB" * 16, "token_type": 0}


@pytest.fixture
def fake_app(monkeypatch, tmp_path):
    class PermissionDeniedError(Exception):
        pass

    records = [
        {"account": key, "hex": str(value).encode().hex()}
        for key, value in {
            "userId": DOCUMENT["phone"],
            "sessionToken": DOCUMENT["session_token"],
            "tokenType": 0,
        }.items()
    ]
    session = MagicMock()
    script = session.create_script.return_value
    script.exports_sync.export_session.return_value = {"ready": True, **DOCUMENT}
    script.exports_sync.session_items.return_value = records
    frida = MagicMock(PermissionDeniedError=PermissionDeniedError)
    frida.attach.return_value = session
    frida.get_device_manager.return_value.add_remote_device.return_value.attach.return_value = session
    monkeypatch.setitem(sys.modules, "frida", frida)
    bridge = tmp_path / "bridges/java.js"
    bridge.parent.mkdir()
    bridge.write_text("// fake bridge")
    monkeypatch.setitem(sys.modules, "frida_tools", SimpleNamespace(__file__=str(tmp_path / "__init__.py")))

    def run(command, **kwargs):
        if Path(command[0]).name == "codesign":
            return SimpleNamespace(stderr="Identifier=com.pal-es.palgate\n")
        if Path(command[0]).name == "ps":
            return SimpleNamespace(
                stdout="501" if command[-1] == "uid=" else "/Example/BlueGate.app/BlueGate"
            )
        return SimpleNamespace(stdout="123")

    monkeypatch.setattr(android.subprocess, "run", run)
    monkeypatch.setattr(macos.sys, "platform", "darwin")
    return SimpleNamespace(
        frida=frida, session=session, script=script, output=tmp_path / "private/session.json"
    )


def arguments(monkeypatch, helper, output, *extra):
    options = ["--adb", "/fake/adb"] if helper is android else ["--pid", "123"]
    monkeypatch.setattr(sys, "argv", ["export", *options, "--output", str(output), *extra])


@pytest.mark.parametrize("helper", [android, macos])
def test_private_export_and_no_identifying_stdout(fake_app, monkeypatch, capsys, helper):
    arguments(monkeypatch, helper, fake_app.output)
    monkeypatch.setattr(macos.os, "geteuid", lambda: 501)
    assert helper.main() == 0
    assert json.loads(fake_app.output.read_text()) == DOCUMENT
    assert fake_app.output.stat().st_mode & 0o777 == 0o600
    assert fake_app.output.parent.stat().st_mode & 0o777 == 0o700
    fake_app.session.detach.assert_called_once()
    captured = capsys.readouterr()
    for private in (*map(str, DOCUMENT.values()), str(fake_app.output)):
        if len(private) > 3:
            assert private not in captured.out + captured.err


def test_root_export_returns_file_to_original_app_owner(fake_app, monkeypatch):
    arguments(monkeypatch, macos, fake_app.output)
    monkeypatch.setattr(macos.os, "geteuid", lambda: 0)
    chown = MagicMock()
    monkeypatch.setattr(macos.os, "fchown", chown)
    monkeypatch.setattr(macos.pwd, "getpwuid", lambda uid: SimpleNamespace(pw_gid=20))
    assert macos.main() == 0
    assert chown.call_args.args[1:] == (501, 20)


@pytest.mark.parametrize("helper", [android, macos])
def test_export_never_follows_output_symlink(fake_app, monkeypatch, helper, tmp_path):
    target = tmp_path / "unrelated"
    target.write_text("must survive")
    fake_app.output.parent.mkdir()
    fake_app.output.symlink_to(target)
    arguments(monkeypatch, helper, fake_app.output)
    with pytest.raises(OSError):
        helper.main()
    assert target.read_text() == "must survive"


@pytest.mark.parametrize("helper", [android, macos])
def test_rpc_exception_is_sanitized_and_detaches(fake_app, monkeypatch, capsys, helper):
    arguments(monkeypatch, helper, fake_app.output)
    fake_app.session.create_script.side_effect = RuntimeError(DOCUMENT["session_token"])
    assert helper.main() == 1
    fake_app.session.detach.assert_called_once()
    assert DOCUMENT["session_token"] not in capsys.readouterr().err
    assert not fake_app.output.exists()


def test_missing_frida_does_not_export(fake_app, monkeypatch, capsys):
    arguments(monkeypatch, macos, fake_app.output)
    monkeypatch.setitem(sys.modules, "frida", None)
    assert macos.main() == 1
    assert "does not have Frida" in capsys.readouterr().err


@pytest.mark.parametrize(
    "mode,code", [("check", 0), ("not_ready", 2), ("invalid", 1), ("bad_pid", 1), ("missing_frida", 1)]
)
def test_android_rejections_and_check_never_write(fake_app, monkeypatch, capsys, mode, code):
    arguments(monkeypatch, android, fake_app.output, "--check")
    if mode == "not_ready":
        fake_app.script.exports_sync.export_session.return_value = None
    elif mode == "invalid":
        fake_app.script.exports_sync.export_session.return_value = {"ready": True}
    elif mode == "bad_pid":
        monkeypatch.setattr(android.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="1 2"))
    elif mode == "missing_frida":
        monkeypatch.setitem(sys.modules, "frida", None)
    assert android.main() == code
    assert not fake_app.output.exists()
    assert DOCUMENT["session_token"] not in capsys.readouterr().out


@pytest.mark.parametrize("args", [[], ["--serial", "real-device"], ["--port", "1"], ["--port", "65536"]])
def test_android_argument_guards(monkeypatch, args):
    monkeypatch.setattr(sys, "argv", ["export", "--adb", "/fake/adb", *args])
    with pytest.raises(SystemExit):
        android.main()


@pytest.mark.parametrize("guard", ["platform", "process", "signature"])
def test_macos_rejects_other_targets(fake_app, monkeypatch, guard):
    arguments(monkeypatch, macos, fake_app.output)
    if guard == "platform":
        monkeypatch.setattr(sys, "platform", "linux")
    else:

        def run(command, **kwargs):
            if Path(command[0]).name == "codesign":
                return SimpleNamespace(stderr="Identifier=unrelated\n")
            return SimpleNamespace(
                stdout="501"
                if command[-1] == "uid="
                else ("/other" if guard == "process" else "/Example/BlueGate.app/BlueGate")
            )

        monkeypatch.setattr(macos.subprocess, "run", run)
    with pytest.raises(SystemExit):
        macos.main()
    fake_app.frida.attach.assert_not_called()


def test_plist_and_json_decoding_is_restricted_to_scalars():
    assert macos.decode_value(plistlib.dumps(b"example")) == "example"
    assert macos.decode_value(b'"example"') == "example"
    assert macos.decode_value(b"[]") == "[]"
    with pytest.raises(ValueError):
        macos.decode_value(plistlib.dumps([1]))
    with pytest.raises(ValueError):
        macos.export_document([])


@pytest.mark.parametrize("module", ["scripts.export_android_session", "scripts.export_macos_session"])
def test_cli_entrypoint_requires_arguments(monkeypatch, module):
    monkeypatch.setattr(sys, "argv", ["export"])
    with pytest.raises(SystemExit):
        runpy.run_path(
            str(android.__file__ if module.endswith("android_session") else macos.__file__),
            run_name="__main__",
        )
