"""Verify real branch identities and merged files without trusting synthetic metadata."""

import json
import subprocess

import pytest

from scripts import check_privacy as privacy

NOREPLY = "noreply@github.com"
PRIVATE = "fixture" + "@example.com"


@pytest.fixture
def merged_repo(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_EVENT_NAME", raising=False)
    monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path).decode().strip()

    git("init", "--quiet")
    git("config", "user.name", "Test contributor")
    git("config", "user.email", NOREPLY)
    (tmp_path / "README.md").write_text("Public fixture")
    git("add", "README.md")
    tree = git("write-tree")
    serial = 0

    def commit(email, *parents):
        nonlocal serial
        serial += 1
        monkeypatch.setenv("GIT_AUTHOR_EMAIL", email)
        monkeypatch.setenv("GIT_COMMITTER_EMAIL", NOREPLY)
        args = ["commit-tree", tree, "-m", f"Synthetic test commit {serial}"]
        for parent in parents:
            args += ["-p", parent]
        return git(*args)

    def prepare(base_private=False, head_private=False):
        ancestor = commit(PRIVATE if base_private else NOREPLY)
        base = commit(NOREPLY, ancestor)
        head = commit(PRIVATE if head_private else NOREPLY, ancestor)
        merge = commit(PRIVATE, base, head)
        git("update-ref", "HEAD", merge)
        event = tmp_path / "event.json"
        event.write_text(json.dumps({"pull_request": {"base": {"sha": base}, "head": {"sha": head}}}))
        monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
        monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
        return event, base, head

    return tmp_path, prepare


def test_verified_github_merge_audits_both_public_histories(merged_repo):
    root, prepare = merged_repo
    _, base, head = prepare()
    assert privacy.history_refs(root) == (base, head)
    assert privacy.audit(root) == []


@pytest.mark.parametrize("branch", ["base", "head"])
def test_private_identity_in_either_branch_or_ancestor_remains_blocking(merged_repo, branch):
    root, prepare = merged_repo
    prepare(base_private=branch == "base", head_private=branch == "head")
    findings = privacy.audit(root)
    assert findings == ["Git history: use private noreply author and committer addresses"]
    assert PRIVATE not in str(findings)


def test_local_merges_do_not_get_a_synthetic_commit_exception(merged_repo, monkeypatch):
    root, prepare = merged_repo
    prepare()
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    assert privacy.history_refs(root) == ("HEAD",)
    assert len(privacy.audit(root)) == 1


@pytest.mark.parametrize("payload", ["bad json", "[]", "{}", '{"pull_request": null}'])
def test_invalid_event_falls_back_to_full_head_history(merged_repo, payload):
    root, prepare = merged_repo
    event, _, _ = prepare()
    event.write_text(payload)
    assert privacy.history_refs(root) == ("HEAD",)
    assert len(privacy.audit(root)) == 1


@pytest.mark.parametrize("sha", [None, True, "--all", "0" * 40])
def test_unverified_parent_cannot_exclude_any_commit(merged_repo, sha):
    root, prepare = merged_repo
    event, _, head = prepare()
    event.write_text(json.dumps({"pull_request": {"base": {"sha": sha}, "head": {"sha": head}}}))
    assert privacy.history_refs(root) == ("HEAD",)
    assert len(privacy.audit(root)) == 1


@pytest.mark.parametrize("missing", ["file", "variable"])
def test_missing_event_never_skips_history(merged_repo, monkeypatch, missing):
    root, prepare = merged_repo
    event, _, _ = prepare()
    if missing == "file":
        event.unlink()
    else:
        monkeypatch.delenv("GITHUB_EVENT_PATH")
    assert privacy.history_refs(root) == ("HEAD",)
    assert len(privacy.audit(root)) == 1


def test_merged_working_tree_is_still_scanned(merged_repo):
    root, prepare = merged_repo
    prepare()
    (root / "README.md").write_text("fixture" + "@gmail.com")
    assert privacy.audit(root) == ["README.md: personal-email"]
