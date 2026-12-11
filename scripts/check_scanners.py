"""Exercise scanner failure controls without real credentials or exploit payloads."""

import argparse
import json
import secrets
import shutil
import string
import sys
import sysconfig
import tempfile
from pathlib import Path

from scripts.audit_dependencies import AuditFailure, run_audit, run_tool, verify_vendor_mitigation

STARTUP_DISABLED_PROBE = """
import sys
sys.path[:0] = sys.argv[1:]
from scripts.audit_dependencies import AuditFailure, verify_vendor_mitigation
try:
    verify_vendor_mitigation()
except AuditFailure:
    raise SystemExit(42)
raise SystemExit(0)
"""


def check_dependency_scanner() -> None:
    verify_vendor_mitigation()
    with tempfile.TemporaryDirectory() as folder:
        requirement = Path(folder) / "control.txt"
        requirement.write_text("orjson==3.13.0\n")
        raw = run_audit(requirement)
    if not any(d["name"] == "orjson" and d["vulns"] for d in raw["dependencies"]):
        raise AuditFailure("The dependency scanner missed the known vulnerable metadata control")
    completed = run_tool(
        [
            sys.executable,
            "-S",
            "-c",
            STARTUP_DISABLED_PROBE,
            str(Path(__file__).resolve().parents[1]),
            sysconfig.get_path("purelib"),
            sysconfig.get_path("platlib"),
        ]
    )
    if completed.returncode != 42:
        raise AuditFailure("The mitigation verifier did not reject disabled Python startup hooks")
    print("PASS: vulnerable metadata detected; inactive mitigation rejected")


def check_secret_scanner() -> None:
    executable = shutil.which("gitleaks")
    if executable is None:
        raise AuditFailure("Gitleaks is not installed")
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        source = root / "source"
        source.mkdir()
        report = root / "report.json"
        payload = source / "control.txt"
        payload.write_text("ordinary public scanner control\n")
        command = [
            executable,
            "dir",
            str(source),
            "--no-banner",
            "--redact",
            "--exit-code=42",
            "--report-format=json",
            "--report-path",
            str(report),
        ]
        if run_tool(command).returncode != 0:
            raise AuditFailure("Gitleaks rejected the clean control")
        # Synthetic format fixture only: this is not an issued GitHub credential.
        fixture = "".join(secrets.SystemRandom().sample(string.ascii_letters + string.digits, 36))
        payload.write_text("token = " + "ghp_" + fixture + "\n")
        result = run_tool(command)
        try:
            findings = json.loads(report.read_text())
        except (OSError, ValueError) as exc:
            raise AuditFailure("Gitleaks did not produce a valid control report") from exc
        if (
            result.returncode != 42
            or not isinstance(findings, list)
            or not any(isinstance(f, dict) and f.get("RuleID") == "github-pat" for f in findings)
        ):
            raise AuditFailure("Gitleaks missed the synthetic credential control")
    print("PASS: clean control accepted; synthetic credential detected (no values printed)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scanner", choices=("dependencies", "secrets"))
    args = parser.parse_args()
    try:
        if args.scanner == "dependencies":
            check_dependency_scanner()
        else:
            check_secret_scanner()
        return 0
    except AuditFailure as exc:
        print(f"Scanner controls failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
