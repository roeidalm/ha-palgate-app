"""Check tracked files and public commit identities without printing private values."""

import json
import os
import re

# fixed Git argv without shell execution.
import subprocess  # nosec B404
from pathlib import Path

RULES = {
    "personal-email": re.compile(
        rb"[A-Z0-9._%+-]+@(?:gmail|googlemail|hotmail|outlook|live|icloud|yahoo)\.[A-Z.]+", re.I
    ),
    "private-home-path": re.compile(rb"[/] (?:Users|home) [/] [^/\s\"']+", re.X),
    "private-service-url": re.compile(rb"https?://[^\s\"'<>]*\.(?:duckdns\.org|ui\.nabu\.casa)", re.I),
}
PRIVATE_NAMES = re.compile(
    r"(^|/)(?:\.private|\.env(?:\..+)?|[^/]*session[^/]*\.json|[^/]*\.pem|id_rsa)(?:/|$)", re.I
)


def git(root: Path, *args: str) -> bytes:
    # Git on the developer/CI PATH, fixed arguments.
    return subprocess.check_output(  # nosec B603, B607
        ["git", *args], cwd=root
    )


def history_refs(root: Path) -> tuple[str, ...]:
    """Audit both PR histories, excluding only GitHub's verified temporary merge."""
    if os.environ.get("GITHUB_EVENT_NAME") != "pull_request":
        return ("HEAD",)
    try:
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
        pull_request = event["pull_request"]
        parents = (pull_request["base"]["sha"], pull_request["head"]["sha"])
        if any(not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha) for sha in parents):
            return ("HEAD",)
    except (OSError, ValueError, KeyError, TypeError):
        return ("HEAD",)
    actual = git(root, "show", "--no-patch", "--format=%P", "HEAD").decode().split()
    if actual != list(parents):
        return ("HEAD",)
    return parents


def audit(root: Path) -> list[str]:
    """Report only rule names and tracked relative paths, never matched values."""
    findings = []
    for raw in git(root, "ls-files", "-z").split(b"\0"):
        if not raw:
            continue
        name = raw.decode("utf-8")
        path = root / name
        if path.is_symlink() or PRIVATE_NAMES.search(name):
            findings.append(f"{name}: private-file-or-symlink")
            continue
        data = path.read_bytes()
        findings.extend(f"{name}: {rule}" for rule, pattern in RULES.items() if pattern.search(data))
    identities = git(root, "log", *history_refs(root), "--format=%ae%n%ce").decode().splitlines()
    if any(
        not re.fullmatch(r"(?:noreply@github\.com|[^@\s]+@users\.noreply\.github\.com)", x)
        for x in identities
    ):
        findings.append("Git history: use private noreply author and committer addresses")
    return findings


def main() -> int:
    findings = audit(Path(__file__).resolve().parents[1])
    for finding in findings:
        print(finding)
    print(f"Privacy checks: {len(findings)} findings")
    return int(bool(findings))


if __name__ == "__main__":
    raise SystemExit(main())
