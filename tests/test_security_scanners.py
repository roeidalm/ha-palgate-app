"""Fail-closed security assessment tests, without exploits or live credentials."""

import copy
import json
import runpy
import subprocess
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import audit_dependencies as audit
from scripts import check_scanners as controls

TODAY = date(2026, 12, 11)


def report(*findings, name="orjson", version="3.13.0"):
    return {"dependencies": [{"name": name, "version": version, "vulns": list(findings)}]}


def known_finding():
    return {"id": "PYSEC-2026-4404", "aliases": ["CVE-2026-111186"]}


@pytest.fixture
def backend(monkeypatch):
    native = SimpleNamespace(loads=json.loads, dumps=json.dumps, Fragment=object())
    module = SimpleNamespace(**vars(native))
    modules = {
        "orjson": module,
        "meteorjson": module,
        "orjson.orjson": native,
        "meteorjson.meteorjson": native,
    }
    versions = dict(audit.REVIEWED_VERSIONS)
    monkeypatch.setattr(audit, "package_version", versions.__getitem__)
    monkeypatch.setattr(audit, "import_module", modules.__getitem__)
    return SimpleNamespace(module=module, native=native, modules=modules, versions=versions)


def test_real_installed_backend_uses_the_official_python_and_native_aliases():
    proof = audit.verify_vendor_mitigation(TODAY)
    assert proof["versions"] == audit.REVIEWED_VERSIONS
    assert proof["reference"] == audit.UPSTREAM_FIX


@pytest.mark.parametrize(
    "breakage", ["version", "python_alias", "native_alias", "export", "missing_export", "roundtrip"]
)
def test_installed_packages_alone_cannot_satisfy_mitigation_proof(backend, breakage):
    if breakage == "version":
        backend.versions["meteorjson"] = "3.12.0"
    elif breakage == "python_alias":
        backend.modules["orjson"] = SimpleNamespace(**vars(backend.module))
    elif breakage == "native_alias":
        backend.modules["orjson.orjson"] = SimpleNamespace(**vars(backend.native))
    elif breakage == "export":
        backend.module.dumps = lambda value: b"{}"
    elif breakage == "missing_export":
        del backend.native.Fragment
    else:
        backend.module.loads = backend.native.loads = lambda value: {}
    with pytest.raises(audit.AuditFailure):
        audit.verify_vendor_mitigation(TODAY)


@pytest.mark.parametrize("missing", ["package", "module"])
def test_missing_vendor_packages_fail_closed(monkeypatch, backend, missing):
    def fail(name):
        raise audit.PackageNotFoundError(name) if missing == "package" else ImportError(name)

    monkeypatch.setattr(audit, "package_version" if missing == "package" else "import_module", fail)
    with pytest.raises(audit.AuditFailure, match="missing"):
        audit.verify_vendor_mitigation(TODAY)


def test_vendor_mitigation_expires_and_does_not_change_raw_findings(backend):
    raw = report(known_finding())
    before = copy.deepcopy(raw)
    result = audit.assess(raw, date(2027, 6, 1))
    assert not result["passed"]
    assert "expired" in result["error"]
    assert result["findings"][0]["status"] == "unresolved"
    assert raw == before


def test_only_known_vendor_mitigated_cves_are_accepted(backend):
    raw = report(known_finding(), {"id": "CVE-2099-99999"})
    before = copy.deepcopy(raw)
    result = audit.assess(raw, TODAY)
    assert not result["passed"]
    assert [f["status"] for f in result["findings"]] == ["vendor-mitigated", "unresolved"]
    assert raw == before


def test_verified_mitigation_passes_with_every_finding_still_present(backend):
    result = audit.assess(report(known_finding(), {"id": "CVE-2026-120505"}), TODAY)
    assert result["passed"] and len(result["findings"]) == 2
    assert all(f["status"] == "vendor-mitigated" for f in result["findings"])


def test_same_cve_on_another_package_is_not_exempted(backend):
    raw = report(known_finding(), name="another-package", version="1.0")
    assert not audit.assess(raw, TODAY)["passed"]
    assert audit.assess(report(name="safe-package", version="1.0"), TODAY)["passed"]


def test_inactive_backend_fails_even_if_database_returns_no_findings(backend):
    backend.modules["orjson"] = None
    result = audit.assess(report(), TODAY)
    assert not result["passed"] and result["error"]


@pytest.mark.parametrize(
    "raw,code",
    [
        (None, 0),
        ({}, 0),
        ({"dependencies": []}, 0),
        ({"dependencies": [None]}, 0),
        ({"dependencies": [{"name": "x", "version": "1", "vulns": [], "skip_reason": "unknown"}]}, 0),
        (report({}), 1),
        (report({"id": ""}), 1),
        (report({"id": "x", "aliases": "bad"}), 1),
        (report({"id": "x", "aliases": [None]}), 1),
        (report(), 1),
        (report(known_finding()), 0),
        (report(), 2),
    ],
)
def test_incomplete_or_inconsistent_scans_never_pass(raw, code):
    with pytest.raises(audit.AuditFailure):
        audit.validate_report(raw, code)


@pytest.mark.parametrize("error", [OSError("private fixture"), subprocess.TimeoutExpired("tool", 180)])
def test_scanner_execution_errors_are_sanitized(monkeypatch, error):
    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(audit.subprocess, "run", fail)
    with pytest.raises(audit.AuditFailure) as failure:
        audit.run_tool(["tool"])
    assert "private fixture" not in str(failure.value)


def test_security_tools_use_argv_without_a_shell(monkeypatch):
    calls = []
    monkeypatch.setattr(audit.subprocess, "run", lambda *a, **kw: calls.append((a, kw)) or "result")
    assert audit.run_tool(["tool", "argument"]) == "result"
    assert calls[0][0] == (["tool", "argument"],)
    assert calls[0][1] == {"capture_output": True, "text": True, "check": False, "timeout": 180}


@pytest.mark.parametrize("fixture", [False, True])
def test_full_scan_is_strict_and_fixture_scan_never_installs_code(monkeypatch, tmp_path, fixture):
    calls = []
    raw = report(name="safe-package", version="1.0")

    def run(command):
        calls.append(command)
        Path(command[command.index("--output") + 1]).write_text(json.dumps(raw))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(audit, "run_tool", run)
    assert audit.run_audit(tmp_path / "control.txt" if fixture else None) == raw
    command = calls[0]
    assert command[:4] == [sys.executable, "-m", "pip_audit", "--strict"]
    assert "--ignore-vuln" not in command
    assert ("--disable-pip" in command) is fixture
    assert ("--no-deps" in command) is fixture


@pytest.mark.parametrize("content", [None, "not JSON"])
def test_missing_or_invalid_report_fails(monkeypatch, content):
    def run(command):
        if content is not None:
            Path(command[command.index("--output") + 1]).write_text(content)
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(audit, "run_tool", run)
    with pytest.raises(audit.AuditFailure, match="JSON"):
        audit.run_audit()


@pytest.mark.parametrize("known", [True, False])
def test_audit_cli_retains_raw_findings_and_reports_status(monkeypatch, backend, tmp_path, known):
    raw = report(known_finding() if known else {"id": "CVE-2099-99999"})
    output, summary = tmp_path / "assessment.json", tmp_path / "summary.md"
    monkeypatch.setattr(sys, "argv", ["audit", "--output", str(output)])
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setattr(audit, "run_audit", lambda: raw)
    assert audit.main() == (0 if known else 1)
    saved = json.loads(output.read_text())
    assert saved["raw_audit"] == raw
    assert saved["assessment"]["passed"] is known
    assert "no findings suppressed" in summary.read_text()


def test_audit_cli_fails_on_scanner_errors(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(sys, "argv", ["audit", "--output", str(tmp_path / "assessment.json")])

    def fail():
        raise audit.AuditFailure("private fixture")

    monkeypatch.setattr(audit, "run_audit", fail)
    assert audit.main() == 1
    assert "private fixture" not in capsys.readouterr().err


def test_dependency_controls_require_detection_and_reject_inactive_hooks(monkeypatch):
    monkeypatch.setattr(controls, "verify_vendor_mitigation", lambda: {})
    monkeypatch.setattr(controls, "run_audit", lambda path: report(known_finding()))
    commands = []
    monkeypatch.setattr(
        controls, "run_tool", lambda command: commands.append(command) or SimpleNamespace(returncode=42)
    )
    controls.check_dependency_scanner()
    assert "-S" in commands[0]
    monkeypatch.setattr(controls, "run_tool", lambda command: SimpleNamespace(returncode=0))
    with pytest.raises(audit.AuditFailure, match="startup hooks"):
        controls.check_dependency_scanner()
    monkeypatch.setattr(controls, "run_audit", lambda path: report())
    with pytest.raises(audit.AuditFailure, match="metadata control"):
        controls.check_dependency_scanner()


@pytest.mark.parametrize(
    "scenario",
    [
        "pass",
        "clean_error",
        "undetected",
        "tool_error",
        "missing",
        "invalid",
        "wrong_rule",
        "object",
        "nondict",
    ],
)
def test_secret_controls_distinguish_detection_from_scanner_errors(monkeypatch, capsys, scenario):
    monkeypatch.setattr(controls.shutil, "which", lambda name: "/fake/gitleaks")
    calls = []

    def run(command):
        calls.append(command)
        assert "--redact" in command
        if len(calls) == 1:
            return SimpleNamespace(returncode=1 if scenario == "clean_error" else 0)
        target = Path(command[command.index("--report-path") + 1])
        data = [{"RuleID": "github-pat"}]
        if scenario == "object":
            data = {}
        if scenario == "nondict":
            data = [None]
        if scenario == "wrong_rule":
            data = [{"RuleID": "another-rule"}]
        if scenario != "missing":
            target.write_text("invalid" if scenario == "invalid" else json.dumps(data))
        return SimpleNamespace(returncode={"undetected": 0, "tool_error": 2}.get(scenario, 42))

    monkeypatch.setattr(controls, "run_tool", run)
    if scenario == "pass":
        controls.check_secret_scanner()
        assert "ghp_" not in capsys.readouterr().out
    else:
        with pytest.raises(audit.AuditFailure):
            controls.check_secret_scanner()


def test_missing_gitleaks_fails_closed(monkeypatch):
    monkeypatch.setattr(controls.shutil, "which", lambda name: None)
    with pytest.raises(audit.AuditFailure, match="not installed"):
        controls.check_secret_scanner()


@pytest.mark.parametrize("scanner", ["dependencies", "secrets"])
def test_control_cli_success_and_failure(monkeypatch, scanner):
    monkeypatch.setattr(sys, "argv", ["control", scanner])
    target = "check_dependency_scanner" if scanner == "dependencies" else "check_secret_scanner"
    monkeypatch.setattr(controls, target, lambda: None)
    assert controls.main() == 0

    def fail():
        raise audit.AuditFailure("control failed")

    monkeypatch.setattr(controls, target, fail)
    assert controls.main() == 1


@pytest.mark.parametrize("module", [audit, controls])
def test_security_entrypoints_reject_unknown_arguments_before_io(monkeypatch, module):
    monkeypatch.setattr(sys, "argv", ["security", "--unknown"])
    with pytest.raises(SystemExit) as error:
        runpy.run_path(str(Path(module.__file__)), run_name="__main__")
    assert error.value.code == 2
