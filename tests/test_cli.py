"""CLI surface: version reporting and branch resolution on a fresh clone."""

from __future__ import annotations

import subprocess
from importlib.metadata import version as installed_version
from pathlib import Path

import pytest
from typer.testing import CliRunner

from premerge import claims as claims_mod, diff, ledger
from premerge.cli import app

runner = CliRunner()

BRANCHES = [
    "agent-auth",
    "agent-refresh",
    "agent-migrate-a",
    "agent-migrate-b",
    "agent-deps-a",
    "agent-deps-b",
]


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
    )


def _clone_with_remote_only_branches(source: Path, target: Path) -> Path:
    """Clone through a bare remote so only ``origin/*`` refs carry the agents."""
    bare = target / "origin.git"
    work = target / "work"
    subprocess.run(
        ["git", "clone", "--bare", str(source), str(bare)],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "clone", str(bare), str(work)],
        check=True,
        capture_output=True,
        text=True,
    )
    return work


def _keys(repo: Path, base: str, branch: str) -> list[tuple[str, str]]:
    claims = claims_mod.extract_claims(repo, base, branch)
    return [(claim.kind, claim.key) for claim in claims]


def test_version_flag_prints_installed_metadata() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0, result.output
    version = installed_version("premerge")
    assert result.output.strip() == version
    assert version.count(".") == 2


def test_help_still_exits_zero_and_lists_version() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0, result.output
    assert "--version" in result.output


def test_branch_and_base_resolve_from_remote_tracking_refs(
    tmp_path: Path, fixture_repo: Path
) -> None:
    work = _clone_with_remote_only_branches(fixture_repo, tmp_path)

    # The agent branch exists only as a remote-tracking ref.
    local = _git(work, "branch", "--list", "agent-auth").stdout.strip()
    assert local == ""
    remote_ref = _git(work, "rev-parse", "--verify", "refs/remotes/origin/agent-auth")
    assert remote_ref.returncode == 0

    # Drop the local base branch too, leaving only origin/main.
    subprocess.run(
        ["git", "-C", str(work), "checkout", "--detach", "origin/main"],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "-C", str(work), "branch", "-D", "main"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert _git(work, "rev-parse", "--verify", "refs/heads/main").returncode != 0

    assert _keys(work, "main", "agent-auth") == _keys(fixture_repo, "main", "agent-auth")


def test_scan_on_fresh_clone_uses_remote_branches(
    tmp_path: Path, fixture_repo: Path
) -> None:
    work = _clone_with_remote_only_branches(fixture_repo, tmp_path)
    result = runner.invoke(
        app,
        [
            "scan",
            "--repo",
            str(work),
            "--base",
            "main",
            *[token for branch in BRANCHES for token in ("--branch", branch)],
        ],
    )
    assert result.exit_code == 0, result.output

    data = ledger.load_ledger(work)
    assert data is not None
    assert {collision["kind"] for collision in data["collisions"]} == {
        "test_fix",
        "symbol_add",
        "migration_add",
        "dep_bump",
    }
    assert data["scan"]["branches"] == sorted(BRANCHES)


def test_unresolved_branch_error_names_every_ref_tried(fixture_repo: Path) -> None:
    with pytest.raises(diff.GitError) as excinfo:
        diff.resolve_branch(fixture_repo, "agent-missing")

    message = str(excinfo.value)
    assert "refs/heads/agent-missing" in message
    assert "refs/remotes/origin/agent-missing" in message
    assert "origin/agent-missing" in message
    assert "\n" not in message

    result = runner.invoke(
        app, ["claims", "--repo", str(fixture_repo), "--branch", "agent-missing"]
    )
    assert result.exit_code == 2
    assert "cannot resolve branch 'agent-missing'" in result.output
