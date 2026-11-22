"""Collision building, the ledger round trip, and the CLI gate flow."""

from __future__ import annotations

from pathlib import Path

import yaml
from typer.testing import CliRunner

from premerge import claims as claims_mod, collide, diff, ledger
from premerge.claims import Claim
from premerge.cli import app

EXPECTATIONS = Path(__file__).resolve().parents[1] / "demo" / "fixture" / "expected_claims.yaml"

runner = CliRunner()

BRANCHES = [
    "agent-auth",
    "agent-refresh",
    "agent-migrate-a",
    "agent-migrate-b",
    "agent-deps-a",
    "agent-deps-b",
]


def _expected_collisions() -> list[dict]:
    return yaml.safe_load(EXPECTATIONS.read_text(encoding="utf-8"))["expect_collisions"]


def _claim(
    branch: str,
    kind: str,
    key: str,
    path: str,
    sig: str = "",
    line: int = 1,
) -> Claim:
    return Claim(
        agent=branch,
        branch=branch,
        base="main",
        kind=kind,
        key=key,
        path=path,
        line=line,
        hunk="@@ -1 +1 @@",
        sig=sig,
    )


def _scan(repo: Path) -> None:
    result = runner.invoke(
        app,
        [
            "scan",
            "--repo",
            str(repo),
            "--base",
            "main",
            *[token for branch in BRANCHES for token in ("--branch", branch)],
        ],
    )
    assert result.exit_code == 0, result.output


def test_fixture_produces_expected_collisions(repo_copy: Path) -> None:
    _scan(repo_copy)
    data = ledger.load_ledger(repo_copy)
    assert data is not None

    got = {
        (c["kind"], c["severity"], c["key"], tuple(c["claims"]))
        for c in data["collisions"]
    }
    want = {
        (
            item["kind"],
            item["severity"],
            item["key"],
            tuple(sorted(item["branches"])),
        )
        for item in _expected_collisions()
    }
    assert got == want

    # The demo pair yields exactly one hard test_fix collision.
    hard_tests = [
        c
        for c in data["collisions"]
        if c["kind"] == "test_fix" and c["severity"] == "hard"
    ]
    assert len(hard_tests) == 1
    assert hard_tests[0]["claims"] == ["agent-auth", "agent-refresh"]

    # And exactly one hard migration collision off one parent revision.
    hard_migrations = [
        c
        for c in data["collisions"]
        if c["kind"] == "migration_add" and c["severity"] == "hard"
    ]
    assert len(hard_migrations) == 1
    assert "down_revision=base00000000" in hard_migrations[0]["key"]


def test_declared_collision_claims_are_normalized_across_branches(
    repo_copy: Path,
) -> None:
    _scan(repo_copy)
    data = ledger.load_ledger(repo_copy)
    assert data is not None

    keys = {(c["kind"], c["key"]) for c in data["collisions"]}
    assert ("test_fix", "test::tests/test_auth.py::test_token_refresh") in keys
    assert ("dep_bump", "dep::pyproject.toml::httpx") in keys

    for collision in data["collisions"]:
        assert collision["id"].startswith("c")
        assert len(collision["id"]) == 9
        assert collision["status"] == "UNRESOLVED"
        assert collision["claims"] == sorted(collision["claims"])


def test_gate_blocks_until_every_hard_collision_is_decided(repo_copy: Path) -> None:
    init = runner.invoke(app, ["init", "--repo", str(repo_copy)])
    assert init.exit_code == 0, init.output
    assert (repo_copy / ".premerge" / "config.yaml").exists()

    _scan(repo_copy)

    blocked = runner.invoke(app, ["gate", "--repo", str(repo_copy)])
    assert blocked.exit_code == 1
    assert "BLOCKING" in blocked.output

    data = ledger.load_ledger(repo_copy)
    assert data is not None
    hard = [c for c in data["collisions"] if c["severity"] == "hard" and c["kind"] == "test_fix"][0]

    decided = runner.invoke(
        app,
        [
            "board",
            "--repo",
            str(repo_copy),
            "--decide",
            f"{hard['id']}=merge",
            "--note",
            "kept agent-auth",
        ],
    )
    assert decided.exit_code == 0, decided.output

    # The migration pair is still hard and unresolved.
    still_blocked = runner.invoke(app, ["gate", "--repo", str(repo_copy)])
    assert still_blocked.exit_code == 1

    data = ledger.load_ledger(repo_copy)
    assert data is not None
    remaining = [
        c
        for c in data["collisions"]
        if c["severity"] == "hard" and c["status"] != "DECIDED"
    ][0]
    resolved = runner.invoke(
        app,
        ["board", "--repo", str(repo_copy), "--decide", f"{remaining['id']}=keep"],
    )
    assert resolved.exit_code == 0, resolved.output

    assert runner.invoke(app, ["gate", "--repo", str(repo_copy)]).exit_code == 0


def test_round_trip_preserves_ledger_bytes(repo_copy: Path) -> None:
    _scan(repo_copy)
    path = repo_copy / ".premerge" / "ledger.yaml"
    first = path.read_bytes()

    parsed = ledger.load_ledger(repo_copy)
    assert parsed is not None
    re_dumped = ledger.dump_yaml(parsed)
    assert re_dumped.encode("utf-8") == first

    ledger.save_ledger(repo_copy, parsed)
    assert path.read_bytes() == first


def test_rescan_after_decision_is_byte_identical_and_keeps_decisions(
    repo_copy: Path,
) -> None:
    _scan(repo_copy)
    data = ledger.load_ledger(repo_copy)
    assert data is not None
    first_hard = [c for c in data["collisions"] if c["severity"] == "hard"][0]

    result = runner.invoke(
        app,
        [
            "board",
            "--repo",
            str(repo_copy),
            "--decide",
            f"{first_hard['id']}=drop",
            "--note",
            "duplicate of the other fix",
        ],
    )
    assert result.exit_code == 0, result.output

    path = repo_copy / ".premerge" / "ledger.yaml"
    decided_bytes = path.read_bytes()
    assert "duplicate of the other fix" in decided_bytes.decode("utf-8")

    _scan(repo_copy)
    assert path.read_bytes() == decided_bytes

    data = ledger.load_ledger(repo_copy)
    assert data is not None
    recorded = [c for c in data["collisions"] if c["id"] == first_hard["id"]]
    assert recorded and recorded[0]["status"] == "DECIDED"
    decisions = [d for d in data["decisions"] if d["collision_id"] == first_hard["id"]]
    assert decisions[0]["choose"] == "drop"
    assert decisions[0]["winner"] in first_hard["claims"]
    assert decisions[0]["by"]
    assert decisions[0]["at"].endswith("+00:00")


def test_show_and_report(repo_copy: Path) -> None:
    _scan(repo_copy)
    data = ledger.load_ledger(repo_copy)
    assert data is not None
    collision = data["collisions"][0]

    shown = runner.invoke(app, ["show", collision["id"], "--repo", str(repo_copy)])
    assert shown.exit_code == 0, shown.output
    assert collision["key"] in shown.output
    assert collision["severity"] in shown.output

    missing = runner.invoke(app, ["show", "c0000000", "--repo", str(repo_copy)])
    assert missing.exit_code == 1

    report = runner.invoke(app, ["report", "--repo", str(repo_copy)])
    assert report.exit_code == 0, report.output

    for branch in BRANCHES:
        assert f"`{branch}`" in report.output
    for collision in data["collisions"]:
        assert collision["key"] in report.output
    assert "## Collision matrix" in report.output
    assert "## Decisions" in report.output
    assert runner.invoke(app, ["report", "--repo", str(repo_copy), "--format", "md"]).output == report.output


def test_report_records_decisions(repo_copy: Path) -> None:
    _scan(repo_copy)
    data = ledger.load_ledger(repo_copy)
    assert data is not None
    collision = data["collisions"][0]

    applied = runner.invoke(
        app,
        [
            "board",
            "--repo",
            str(repo_copy),
            "--decide",
            f"{collision['id']}=keep",
            "--note",
            "keep both",
        ],
    )
    assert applied.exit_code == 0, applied.output

    report = runner.invoke(app, ["report", "--repo", str(repo_copy)])
    assert f"`{collision['id']}` **keep**" in report.output
    assert "keep both" in report.output


def test_soft_dependency_collision_requires_divergent_specs() -> None:
    same = [
        _claim("a", "dep_bump", "dep::pyproject.toml::httpx", "pyproject.toml", ">=0.27 -> >=0.28"),
        _claim("b", "dep_bump", "dep::pyproject.toml::httpx", "pyproject.toml", ">=0.27 -> >=0.28"),
    ]
    assert collide.build_collisions(same) == []

    divergent = same + [
        _claim("c", "dep_bump", "dep::pyproject.toml::httpx", "pyproject.toml", ">=0.27 -> >=0.29")
    ]
    collisions = collide.build_collisions(divergent)
    assert len(collisions) == 1
    assert collisions[0]["severity"] == "soft"
    assert collisions[0]["claims"] == ["a", "b", "c"]


def test_symbol_severity_depends_on_path() -> None:
    same_file = [
        _claim("a", "symbol_add", "symbol::python::helper", "src/app/util.py"),
        _claim("b", "symbol_add", "symbol::python::helper", "src/app/util.py"),
    ]
    other_file = [
        _claim("a", "symbol_add", "symbol::python::helper", "src/app/util.py"),
        _claim("b", "symbol_add", "symbol::python::helper", "src/app/other.py"),
    ]
    assert collide.build_collisions(same_file)[0]["severity"] == "hard"
    assert collide.build_collisions(other_file)[0]["severity"] == "soft"


def test_symbol_hard_collision_survives_a_third_branch_elsewhere() -> None:
    """A same-path pair stays blocking when another branch adds the name at
    a different path; extra branches must not downgrade the pair to soft."""
    collisions = collide.build_collisions(
        [
            _claim("a", "symbol_add", "symbol::python::retry", "src/app/util.py"),
            _claim("b", "symbol_add", "symbol::python::retry", "src/app/util.py"),
            _claim("c", "symbol_add", "symbol::python::retry", "src/app/other.py"),
        ]
    )
    hard = [c for c in collisions if c["severity"] == "hard"]
    soft = [c for c in collisions if c["severity"] == "soft"]

    assert len(hard) == 1
    assert hard[0]["kind"] == "symbol_add"
    assert hard[0]["key"] == "symbol::python::retry"
    assert hard[0]["claims"] == ["a", "b"]
    assert collide.blockers(collisions) == hard

    # The cross-path name match is still reported, separately from the block.
    assert len(soft) == 1
    assert soft[0]["claims"] == ["a", "b", "c"]
    assert soft[0]["id"] != hard[0]["id"]


def test_migration_fork_on_one_parent_collides_even_with_new_hashes() -> None:
    claims = [
        _claim(
            "a",
            "migration_add",
            "migration::migrations/versions::aaa111",
            "migrations/versions/2024_01_01-aaa111_add_a.py",
            "revision=aaa111 down_revision=base000",
        ),
        _claim(
            "b",
            "migration_add",
            "migration::migrations/versions::bbb222",
            "migrations/versions/bbb222_add_b.py",
            "revision=bbb222 down_revision=base000",
        ),
        _claim(
            "c",
            "migration_add",
            "migration::migrations/versions::ccc333",
            "migrations/versions/ccc333_add_c.py",
            "revision=ccc333 down_revision=other000",
        ),
    ]
    collisions = collide.build_collisions(claims)
    assert len(collisions) == 1
    assert collisions[0]["key"] == "migration::migrations/versions::down_revision=base000"
    assert collisions[0]["claims"] == ["a", "b"]
    assert collisions[0]["severity"] == "hard"


def test_two_root_migrations_in_one_directory_collide_hard() -> None:
    """Two fresh roots under one directory fork Alembic exactly like two
    children of one revision, so a None parent must take part."""
    collisions = collide.build_collisions(
        [
            _claim(
                "a",
                "migration_add",
                "migration::migrations/versions::a0000000",
                "migrations/versions/a0000000_init_a.py",
                "revision=a0000000 down_revision=None",
            ),
            _claim(
                "b",
                "migration_add",
                "migration::migrations/versions::b0000000",
                "migrations/versions/b0000000_init_b.py",
                "revision=b0000000 down_revision=None",
            ),
            _claim(
                "c",
                "migration_add",
                "migration::migrations/other::c0000000",
                "migrations/other/c0000000_init_c.py",
                "revision=c0000000 down_revision=None",
            ),
        ]
    )
    assert len(collisions) == 1
    assert collisions[0]["key"] == "migration::migrations/versions::down_revision=None"
    assert collisions[0]["claims"] == ["a", "b"]
    assert collisions[0]["severity"] == "hard"
    assert collide.blockers(collisions) == collisions


def test_annotated_root_migrations_in_one_directory_collide_hard() -> None:
    """Stock Alembic templates annotate ``down_revision``; two annotated roots
    must still meet on the rendered None parent."""
    template = (
        "from typing import Sequence, Union\n\n"
        'revision: str = "{revision}"\n'
        "down_revision: Union[str, None] = None\n"
        "branch_labels: Union[str, Sequence[str], None] = None\n"
        "depends_on: Union[str, Sequence[str], None] = None\n"
    )
    claims: list[Claim] = []
    for branch, revision in (("a", "a0000000"), ("b", "b0000000")):
        change = diff.FileChange(
            path=f"migrations/versions/{revision}_init.py", status="A"
        )
        claims.extend(
            claims_mod._migration_claims(
                "main", branch, change, template.format(revision=revision), ".py"
            )
        )

    collisions = collide.build_collisions(claims)

    assert len(collisions) == 1
    assert collisions[0]["key"] == "migration::migrations/versions::down_revision=None"
    assert collisions[0]["claims"] == ["a", "b"]
    assert collisions[0]["severity"] == "hard"
    assert collide.blockers(collisions) == collisions


def test_collision_ids_are_order_independent() -> None:
    first = collide.collision_id("test_fix", "test::x.py::test_y", ["a", "b"])
    second = collide.collision_id("test_fix", "test::x.py::test_y", ["b", "a"])
    assert first == second
    assert first != collide.collision_id("test_fix", "test::x.py::test_y", ["a", "c"])


def test_gate_without_ledger_fails_closed(repo_copy: Path) -> None:
    result = runner.invoke(app, ["gate", "--repo", str(repo_copy)])
    assert result.exit_code == 2
    assert "premerge scan" in result.output


def test_merge_base_is_per_branch(fixture_repo: Path) -> None:
    auth_base = diff.merge_base(fixture_repo, "main", "agent-auth")
    deps_base = diff.merge_base(fixture_repo, "main", "agent-deps-a")
    assert auth_base == deps_base  # every branch forks from the same main

    extracted = claims_mod.extract_claims(fixture_repo, "main", "agent-auth")
    assert all(claim.base == "main" for claim in extracted)
