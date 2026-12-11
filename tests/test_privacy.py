"""Synthetic privacy fixtures: no real account identifiers."""

import runpy
from pathlib import Path

import pytest

from scripts import check_privacy as privacy


def mock_git(monkeypatch, files, identity=b"noreply@github.com\n"):
    def git(root, *args):
        return "\0".join(files).encode() + b"\0" if args[0] == "ls-files" else identity

    monkeypatch.setattr(privacy, "git", git)


def test_public_files_and_noreply_history_pass(tmp_path, monkeypatch):
    (tmp_path / "README.md").write_text("Public project documentation")
    mock_git(monkeypatch, ["README.md"], b"noreply@github.com\n123+bot@users.noreply.github.com\n")
    assert privacy.audit(tmp_path) == []


@pytest.mark.parametrize("name", [".env", ".env.local", ".private/data", "session.json", "identity.pem"])
def test_private_filenames_rejected_before_reading(tmp_path, monkeypatch, name):
    mock_git(monkeypatch, [name])
    assert privacy.audit(tmp_path) == [f"{name}: private-file-or-symlink"]


def test_symlinks_cannot_read_untracked_private_files(tmp_path, monkeypatch):
    path = tmp_path / "README.md"
    path.symlink_to(tmp_path / "not-readable")
    mock_git(monkeypatch, [path.name])
    assert privacy.audit(tmp_path) == ["README.md: private-file-or-symlink"]


@pytest.mark.parametrize(
    "data,rule",
    [
        (b"fixture" + b"@gmail.com", "personal-email"),
        (b"/" + b"Users/test/Documents", "private-home-path"),
        (b"https://fixture" + b".duckdns.org", "private-service-url"),
    ],
)
def test_reports_rules_without_repeating_private_values(tmp_path, monkeypatch, data, rule):
    (tmp_path / "README.md").write_bytes(data)
    mock_git(monkeypatch, ["README.md"])
    assert privacy.audit(tmp_path) == [f"README.md: {rule}"]


def test_personal_commit_metadata_is_rejected_without_printing_identity(tmp_path, monkeypatch):
    mock_git(monkeypatch, [], b"fixture" + b"@example.com\n")
    result = privacy.audit(tmp_path)
    assert len(result) == 1
    assert "fixture" not in str(result)


def test_git_uses_fixed_argv_without_shell(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(privacy.subprocess, "check_output", lambda *a, **kw: calls.append((a, kw)) or b"ok")
    assert privacy.git(tmp_path, "ls-files", "-z") == b"ok"
    assert calls == [((["git", "ls-files", "-z"],), {"cwd": tmp_path})]


@pytest.mark.parametrize("findings,code", [([], 0), (["path: rule"], 1)])
def test_cli_exit_status_and_sanitized_output(monkeypatch, capsys, findings, code):
    monkeypatch.setattr(privacy, "audit", lambda root: findings)
    assert privacy.main() == code
    assert f"Privacy checks: {len(findings)} findings" in capsys.readouterr().out


def test_real_privacy_entrypoint():
    # Run the read-only public source/metadata audit, without loading any session.
    with pytest.raises(SystemExit) as error:
        runpy.run_path(str(Path(privacy.__file__)), run_name="__main__")
    assert error.value.code == 0
