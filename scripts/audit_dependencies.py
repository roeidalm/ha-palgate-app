"""Retain every pip-audit finding and verify Home Assistant's temporary vendor mitigation."""

from __future__ import annotations

import argparse
import json
import os
import subprocess  # nosec B404
import sys
import tempfile
from datetime import UTC, date, datetime
from importlib import import_module
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as package_version
from pathlib import Path

UPSTREAM_FIX = "https://github.com/home-assistant/core/pull/197772"
MITIGATION_EXPIRES = date(2027, 5, 31)
REVIEWED_VERSIONS = {
    "homeassistant": "2026.12.2",
    "orjson": "3.13.0",
    "meteorjson": "3.13.0",
    "meteorjson-orjson": "0.1.0",
}
PATCHED_CVES = frozenset(
    {"CVE-2026-111182", "CVE-2026-111186", "CVE-2026-111189", "CVE-2026-120505", "CVE-2026-120506"}
)


class AuditFailure(RuntimeError):
    """A scanner or mitigation check could not be completed safely."""


def run_tool(command: list[str]) -> subprocess.CompletedProcess:
    """Use explicit argv and sanitized errors; never execute through a shell."""
    try:
        return subprocess.run(  # nosec B603
            command, capture_output=True, text=True, check=False, timeout=180
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AuditFailure("Security tool could not complete") from exc


def validate_report(report: object, exit_code: int) -> dict:
    """Reject incomplete scans, malformed output and inconsistent exit codes."""
    if not isinstance(report, dict) or not isinstance(report.get("dependencies"), list):
        raise AuditFailure("Invalid dependency audit report")
    if not report["dependencies"]:
        raise AuditFailure("Dependency scan returned an empty inventory")
    findings = 0
    for dependency in report["dependencies"]:
        if (
            not isinstance(dependency, dict)
            or not isinstance(dependency.get("name"), str)
            or not isinstance(dependency.get("version"), str)
            or not isinstance(dependency.get("vulns"), list)
            or "skip_reason" in dependency
        ):
            raise AuditFailure("Dependency scan was incomplete")
        for finding in dependency["vulns"]:
            if (
                not isinstance(finding, dict)
                or not isinstance(finding.get("id"), str)
                or not finding["id"]
                or not isinstance(finding.get("aliases", []), list)
                or not all(isinstance(alias, str) for alias in finding.get("aliases", []))
            ):
                raise AuditFailure("Invalid vulnerability record")
            findings += 1
    if exit_code not in (0, 1) or (exit_code == 0) != (findings == 0):
        raise AuditFailure("Dependency scanner exit code did not match its report")
    return report


def run_audit(requirements: Path | None = None) -> dict:
    """Scan the complete installed environment, or a metadata-only control fixture."""
    with tempfile.TemporaryDirectory() as folder:
        output = Path(folder) / "audit.json"
        command = [
            sys.executable,
            "-m",
            "pip_audit",
            "--strict",
            "--format=json",
            "--progress-spinner=off",
            "--output",
            str(output),
        ]
        if requirements is not None:
            # Controls query advisory metadata only; never install vulnerable code.
            command.extend(["--no-deps", "--disable-pip", "-r", str(requirements)])
        completed = run_tool(command)
        try:
            report = json.loads(output.read_text())
        except (OSError, ValueError) as exc:
            raise AuditFailure("Dependency scanner did not produce a valid JSON report") from exc
    return validate_report(report, completed.returncode)


def verify_vendor_mitigation(today: date | None = None) -> dict:
    """Check actual Python/native bindings, not just installed package names."""
    if (today or datetime.now(UTC).date()) > MITIGATION_EXPIRES:
        raise AuditFailure("The temporary vendor mitigation has expired; review an upstream replacement")
    try:
        versions = {name: package_version(name) for name in REVIEWED_VERSIONS}
        if versions != REVIEWED_VERSIONS:
            raise AuditFailure("Dependency versions differ from the reviewed vendor mitigation")
        compatibility = import_module("orjson")
        patched = import_module("meteorjson")
        compatibility_native = import_module("orjson.orjson")
        patched_native = import_module("meteorjson.meteorjson")
    except (PackageNotFoundError, ImportError) as exc:
        raise AuditFailure("The reviewed vendor mitigation is missing") from exc
    if compatibility is not patched or compatibility_native is not patched_native:
        raise AuditFailure("The orjson import hook is inactive")
    for name in ("loads", "dumps", "Fragment"):
        expected = getattr(patched_native, name, None)
        if expected is None or getattr(compatibility, name, None) is not expected:
            raise AuditFailure("JSON functions do not resolve to the patched native backend")
    # Ordinary functional check only; no vulnerability payloads are executed.
    sample = {"scanner_control": [1, True, None, "ok"]}
    if compatibility.loads(compatibility.dumps(sample)) != sample:
        raise AuditFailure("The patched JSON backend failed its functional check")
    return {"versions": versions, "expires": MITIGATION_EXPIRES.isoformat(), "reference": UPSTREAM_FIX}


def assess(report: dict, today: date | None = None) -> dict:
    """Keep raw findings visible; unknown advisories and failed proofs remain blocking."""
    proof = None
    error = None
    if any(d["name"] == "orjson" and d["version"] == "3.13.0" for d in report["dependencies"]):
        try:
            proof = verify_vendor_mitigation(today)
        except AuditFailure as exc:
            error = str(exc)
    findings = []
    for dependency in report["dependencies"]:
        for finding in dependency["vulns"]:
            identifiers = {finding["id"], *finding.get("aliases", [])}
            mitigated = (
                proof is not None
                and dependency["name"] == "orjson"
                and dependency["version"] == "3.13.0"
                and bool(identifiers & PATCHED_CVES)
            )
            findings.append(
                {
                    "package": dependency["name"],
                    "version": dependency["version"],
                    "id": finding["id"],
                    "status": "vendor-mitigated" if mitigated else "unresolved",
                }
            )
    unresolved = sum(f["status"] == "unresolved" for f in findings)
    return {"passed": unresolved == 0 and error is None, "findings": findings, "proof": proof, "error": error}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("dependency-assessment.json"))
    args = parser.parse_args()
    try:
        raw = run_audit()
        assessment = assess(raw)
        args.output.write_text(json.dumps({"raw_audit": raw, "assessment": assessment}, indent=2) + "\n")
        lines = ["Dependency security assessment (no findings suppressed):"]
        lines.extend(
            f"- {f['package']} {f['version']} {f['id']}: {f['status']}" for f in assessment["findings"]
        )
        if assessment["proof"]:
            lines.append(f"Verified vendor mitigation, valid through {MITIGATION_EXPIRES}: {UPSTREAM_FIX}")
        if assessment["error"]:
            lines.append(assessment["error"])
        lines.append("PASS" if assessment["passed"] else "FAIL")
        message = "\n".join(lines) + "\n"
        print(message, end="")
        if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
            with Path(summary).open("a") as stream:
                stream.write("\n" + message)
        return 0 if assessment["passed"] else 1
    except (AuditFailure, OSError) as exc:
        print(f"Security assessment could not complete ({type(exc).__name__})", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
