"""CLI surface: version reporting and branch resolution on a fresh clone."""

from __future__ import annotations

import shutil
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


def _invoke_scan(repo: Path, branches: list[str]) -> object:
    return runner.invoke(
        app,
        [
            "scan",
            "--repo",
            str(repo),
            "--base",
            "main",
            *[token for branch in branches for token in ("--branch", branch)],
        ],
    )


def _commit_all(repo: Path, message: str) -> None:
    added = _git(repo, "add", "-u")
    assert added.returncode == 0, added.stderr
    result = _git(
        repo,
        "-c",
        "user.name=Fixture Bot",
        "-c",
        "user.email=fixture@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-q",
        "-m",
        message,
    )
    assert result.returncode == 0, result.stderr


def _reduce_to_two_branches(repo: Path) -> None:
    for branch in BRANCHES:
        if branch not in ("agent-auth", "agent-refresh"):
            _git(repo, "branch", "-D", branch)


def _prepare_two_branch_repo(tmp_path: Path, fixture_repo: Path) -> Path:
    repo = tmp_path / "repo"
    shutil.copytree(fixture_repo, repo, symlinks=True)
    _reduce_to_two_branches(repo)
    assert runner.invoke(app, ["init", "--repo", str(repo)]).exit_code == 0
    scanned = _invoke_scan(repo, ["agent-auth", "agent-refresh"])
    assert scanned.exit_code == 0, scanned.output
    return repo


def test_gate_fails_closed_when_scanned_branch_moves(
    tmp_path: Path, fixture_repo: Path
) -> None:
    repo = _prepare_two_branch_repo(tmp_path, fixture_repo)

    decided = runner.invoke(
        app, ["board", "--repo", str(repo), "--decide", "c5efeaab2=merge"]
    )
    assert decided.exit_code == 0, decided.output
    assert runner.invoke(app, ["gate", "--repo", str(repo)]).exit_code == 0

    checked_out = _git(repo, "checkout", "-q", "agent-auth")
    assert checked_out.returncode == 0, checked_out.stderr
    segment = repo / "tests" / "test_segment.py"
    text = segment.read_text(encoding="utf-8")
    old = '        with pytest.raises(ValueError, match="empty"):\n            split_width("", 7)'
    new = (
        '        with pytest.raises(ValueError, match="must not be empty"):\n'
        '            split_width("", 9)'
    )
    assert old in text
    segment.write_text(text.replace(old, new, 1), encoding="utf-8")
    _commit_all(repo, "also tighten the long-text empty assertion")
    assert _git(repo, "checkout", "-q", "main").returncode == 0

    stale = runner.invoke(app, ["gate", "--repo", str(repo)])
    assert stale.exit_code != 0
    assert "ledger is stale" in stale.output
    assert "premerge scan" in stale.output
    assert "premerge gate: clean" not in stale.output

    rescanned = _invoke_scan(repo, ["agent-auth", "agent-refresh"])
    assert rescanned.exit_code == 0, rescanned.output
    data = ledger.load_ledger(repo)
    assert data is not None
    statuses = {collision["id"]: collision["status"] for collision in data["collisions"]}
    assert statuses["c5efeaab2"] == "DECIDED"
    assert statuses["ce9407a9b"] == "UNRESOLVED"

    blocked = runner.invoke(app, ["gate", "--repo", str(repo)])
    assert blocked.exit_code == 1
    assert "ce9407a9b" in blocked.output

    cleared = runner.invoke(
        app, ["board", "--repo", str(repo), "--decide", "ce9407a9b=merge"]
    )
    assert cleared.exit_code == 0, cleared.output
    assert runner.invoke(app, ["gate", "--repo", str(repo)]).exit_code == 0


def test_gate_fails_closed_when_repository_branches_were_not_scanned(
    repo_copy: Path,
) -> None:
    assert runner.invoke(app, ["init", "--repo", str(repo_copy)]).exit_code == 0
    assert _invoke_scan(repo_copy, ["agent-auth", "agent-refresh"]).exit_code == 0
    assert (
        runner.invoke(
            app, ["board", "--repo", str(repo_copy), "--decide", "c5efeaab2=merge"]
        ).exit_code
        == 0
    )

    stale = runner.invoke(app, ["gate", "--repo", str(repo_copy)])
    assert stale.exit_code != 0
    assert "ledger is stale" in stale.output
    assert "agent-migrate-a" in stale.output
    assert "agent-migrate-b" in stale.output
    assert "premerge scan" in stale.output
    assert "premerge gate: clean" not in stale.output

    rescanned = _invoke_scan(repo_copy, BRANCHES)
    assert rescanned.exit_code == 0, rescanned.output
    blocked = runner.invoke(app, ["gate", "--repo", str(repo_copy)])
    assert blocked.exit_code == 1
    assert "BLOCKING" in blocked.output
    assert "down_revision=base00000000" in blocked.output


def test_rescan_after_branch_rewrite_requires_reconfirmation(
    tmp_path: Path, fixture_repo: Path
) -> None:
    repo = _prepare_two_branch_repo(tmp_path, fixture_repo)
    decided = runner.invoke(
        app, ["board", "--repo", str(repo), "--decide", "c5efeaab2=merge"]
    )
    assert decided.exit_code == 0, decided.output
    assert runner.invoke(app, ["gate", "--repo", str(repo)]).exit_code == 0

    assert _git(repo, "checkout", "-q", "agent-auth").returncode == 0
    auth_test = repo / "tests" / "test_auth.py"
    text = auth_test.read_text(encoding="utf-8")
    old = (
        "    # first hop must stay pinned to the seed\n"
        '    assert tokens[0] == "seed-base"'
    )
    new = (
        "    # first hop stays pinned after the rewrite\n"
        "    assert len(tokens[0]) == 6\n"
        '    assert tokens[0] == "seed-rewritten"'
    )
    assert old in text
    auth_test.write_text(text.replace(old, new, 1), encoding="utf-8")
    _commit_all(repo, "rewrite the pinned first-hop assertion")
    amended = _git(
        repo,
        "-c",
        "user.name=Fixture Bot",
        "-c",
        "user.email=fixture@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-q",
        "--amend",
        "--no-edit",
    )
    assert amended.returncode == 0, amended.stderr
    assert _git(repo, "checkout", "-q", "main").returncode == 0

    rescanned = _invoke_scan(repo, ["agent-auth", "agent-refresh"])
    assert rescanned.exit_code == 0, rescanned.output
    assert "re-confirm" in rescanned.output

    data = ledger.load_ledger(repo)
    assert data is not None
    collision = [c for c in data["collisions"] if c["id"] == "c5efeaab2"][0]
    assert collision["status"] == "UNRESOLVED"
    assert collision.get("reconfirm") is True
    assert all(d["collision_id"] != "c5efeaab2" for d in data["decisions"])

    blocked = runner.invoke(app, ["gate", "--repo", str(repo)])
    assert blocked.exit_code == 1

    reconfirmed = runner.invoke(
        app, ["board", "--repo", str(repo), "--decide", "c5efeaab2=merge"]
    )
    assert reconfirmed.exit_code == 0, reconfirmed.output
    assert runner.invoke(app, ["gate", "--repo", str(repo)]).exit_code == 0


def test_board_decide_resolves_remote_only_winner_timestamp(
    tmp_path: Path, fixture_repo: Path
) -> None:
    work = _clone_with_remote_only_branches(fixture_repo, tmp_path)
    scanned = _invoke_scan(work, ["agent-auth", "agent-refresh"])
    assert scanned.exit_code == 0, scanned.output

    implied = runner.invoke(
        app,
        [
            "board",
            "--repo",
            str(work),
            "--decide",
            "c5efeaab2=merge",
            "--note",
            "x",
        ],
    )
    assert implied.exit_code == 0, implied.output
    data = ledger.load_ledger(work)
    assert data is not None
    assert data["decisions"][0]["at"] == "2026-01-02T00:00:00+00:00"

    explicit = runner.invoke(
        app,
        [
            "board",
            "--repo",
            str(work),
            "--decide",
            "c5efeaab2=merge:agent-auth",
        ],
    )
    assert explicit.exit_code == 0, explicit.output
    data = ledger.load_ledger(work)
    assert data is not None
    assert data["decisions"][0]["at"] == "2026-01-02T00:00:00+00:00"
    assert data["decisions"][0]["winner"] == "agent-auth"


def test_board_decide_rejects_unresolved_winner_without_writing(
    repo_copy: Path,
) -> None:
    assert runner.invoke(app, ["init", "--repo", str(repo_copy)]).exit_code == 0
    assert _invoke_scan(repo_copy, BRANCHES).exit_code == 0
    path = ledger.ledger_path(repo_copy)
    before = path.read_bytes()

    result = runner.invoke(
        app,
        [
            "board",
            "--repo",
            str(repo_copy),
            "--decide",
            "c5efeaab2=merge:agent-missing",
        ],
    )
    assert result.exit_code != 0
    assert "agent-missing" in result.output
    assert path.read_bytes() == before
    assert b"at: ''" not in path.read_bytes()


def test_board_batch_is_atomic_when_one_item_is_invalid(repo_copy: Path) -> None:
    assert runner.invoke(app, ["init", "--repo", str(repo_copy)]).exit_code == 0
    assert _invoke_scan(repo_copy, BRANCHES).exit_code == 0
    path = ledger.ledger_path(repo_copy)
    before = path.read_bytes()

    broken = runner.invoke(
        app,
        [
            "board",
            "--repo",
            str(repo_copy),
            "--decide",
            "c5efeaab2=merge",
            "--decide",
            "c0000000=merge",
        ],
    )
    assert broken.exit_code == 2
    assert "premerge: no collision 'c0000000' in the ledger" in broken.output
    assert path.read_bytes() == before
    assert runner.invoke(app, ["gate", "--repo", str(repo_copy)]).exit_code == 1

    reversed_batch = runner.invoke(
        app,
        [
            "board",
            "--repo",
            str(repo_copy),
            "--decide",
            "c0000000=merge",
            "--decide",
            "c5efeaab2=merge",
        ],
    )
    assert reversed_batch.exit_code == 2
    assert path.read_bytes() == before


def test_board_valid_batch_saves_ledger_once(
    repo_copy: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert runner.invoke(app, ["init", "--repo", str(repo_copy)]).exit_code == 0
    assert _invoke_scan(repo_copy, BRANCHES).exit_code == 0
    path = ledger.ledger_path(repo_copy)
    calls: list[Path] = []
    real_save = ledger.save_ledger

    def counting_save(repo: Path, data: dict) -> Path:
        calls.append(repo)
        return real_save(repo, data)

    monkeypatch.setattr(ledger, "save_ledger", counting_save)
    result = runner.invoke(
        app,
        [
            "board",
            "--repo",
            str(repo_copy),
            "--decide",
            "c5efeaab2=merge",
            "--decide",
            "c72f37262=merge",
        ],
    )
    assert result.exit_code == 0, result.output
    assert len(calls) == 1
    data = ledger.load_ledger(repo_copy)
    assert data is not None
    assert {d["collision_id"] for d in data["decisions"]} == {
        "c5efeaab2",
        "c72f37262",
    }
    assert all(
        collision["status"] == "DECIDED"
        for collision in data["collisions"]
        if collision["severity"] == "hard"
    )
    assert path.exists()
    assert runner.invoke(app, ["gate", "--repo", str(repo_copy)]).exit_code == 0


def test_corrupt_ledger_reports_actionable_error_without_traceback(
    repo_copy: Path,
) -> None:
    assert runner.invoke(app, ["init", "--repo", str(repo_copy)]).exit_code == 0
    assert _invoke_scan(repo_copy, BRANCHES).exit_code == 0
    path = ledger.ledger_path(repo_copy)
    path.write_text("schema: 1\nscan:\n  base: [unclosed\n", encoding="utf-8")

    commands = [
        ["gate", "--repo", str(repo_copy)],
        ["board", "--repo", str(repo_copy)],
        ["show", "c0000000", "--repo", str(repo_copy)],
        ["report", "--repo", str(repo_copy)],
        ["scan", "--repo", str(repo_copy), "--branch", "agent-auth", "--branch", "agent-refresh"],
    ]
    for args in commands:
        result = runner.invoke(app, args)
        assert result.exit_code != 0, (args, result.output)
        assert "Traceback" not in result.output
        assert str(path) in result.output
        assert "YAML" in result.output

    path.unlink()
    rebuilt = _invoke_scan(repo_copy, BRANCHES)
    assert rebuilt.exit_code == 0, rebuilt.output
    assert ledger.load_ledger(repo_copy) is not None


def test_init_rejects_unparsable_config_and_leaves_it_untouched(
    repo_copy: Path,
) -> None:
    config = repo_copy / ".premerge" / "config.yaml"
    config.parent.mkdir(parents=True, exist_ok=True)
    raw = b"schema: 1\nkinds: [unclosed\n"
    config.write_bytes(raw)

    result = runner.invoke(app, ["init", "--repo", str(repo_copy)])
    assert result.exit_code != 0
    assert "Traceback" not in result.output
    assert str(config) in result.output
    assert "YAML" in result.output
    assert config.read_bytes() == raw


def test_failed_ledger_save_keeps_previous_bytes_and_cleans_temp(
    repo_copy: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert runner.invoke(app, ["init", "--repo", str(repo_copy)]).exit_code == 0
    assert _invoke_scan(repo_copy, BRANCHES).exit_code == 0
    path = ledger.ledger_path(repo_copy)
    before = path.read_bytes()
    data = ledger.load_ledger(repo_copy)
    assert data is not None

    def fail_replace(src: object, dst: object) -> None:
        raise OSError("simulated disk full")

    monkeypatch.setattr(ledger.os, "replace", fail_replace)
    with pytest.raises(OSError):
        ledger.save_ledger(repo_copy, data)

    assert path.read_bytes() == before
    assert [p.name for p in path.parent.iterdir() if p.name.endswith(".tmp")] == []

    def fail_save(repo: Path, ledger_data: dict) -> Path:
        raise OSError("simulated disk full")

    monkeypatch.setattr(ledger, "save_ledger", fail_save)
    result = runner.invoke(
        app, ["board", "--repo", str(repo_copy), "--decide", "c5efeaab2=merge"]
    )
    assert result.exit_code != 0
    assert "Traceback" not in result.output
    assert "cannot write" in result.output
    assert path.read_bytes() == before
