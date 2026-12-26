"""Claim extraction against the hand-labelled demo fixture."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from premerge import claims as claims_mod, diff, ledger
from premerge.cli import app

EXPECTATIONS = Path(__file__).resolve().parents[1] / "demo" / "fixture" / "expected_claims.yaml"

runner = CliRunner()


def _expected() -> dict:
    return yaml.safe_load(EXPECTATIONS.read_text(encoding="utf-8"))


def _branch_claims(repo: Path, branch: str) -> list[claims_mod.Claim]:
    return claims_mod.extract_claims(repo, "main", branch)


def _key_set(claims: list[claims_mod.Claim]) -> set[tuple[str, str]]:
    return {(claim.kind, claim.key) for claim in claims}


def test_fixture_has_six_agent_branches(fixture_repo: Path) -> None:
    output = subprocess.run(
        ["git", "-C", str(fixture_repo), "branch", "--format=%(refname:short)"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    branches = set(output.split())
    expected = set(_expected()["branches"])
    assert branches == expected | {"main"}
    assert len(expected) == 6


@pytest.mark.parametrize("branch", sorted(yaml.safe_load(EXPECTATIONS.read_text())["branches"]))
def test_claim_keys_match_hand_labels(fixture_repo: Path, branch: str) -> None:
    expected = _expected()["branches"][branch]
    got = _key_set(_branch_claims(fixture_repo, branch))
    want = {(item["kind"], item["key"]) for item in expected["claims"]}
    assert got == want, f"{branch}: missing={want - got} unexpected={got - want}"

    for item in expected.get("absent", []):
        assert all(key != item for _, key in got), f"{branch} unexpectedly claimed {item}"


def test_claims_carry_location_metadata(fixture_repo: Path) -> None:
    for branch in _expected()["branches"]:
        for claim in _branch_claims(fixture_repo, branch):
            assert claim.path
            assert claim.line >= 1
            assert claim.hunk.startswith("@@")
            assert claim.base == "main"
            assert claim.agent == claim.branch == branch
            assert claim.sig


def test_same_named_methods_under_classes_stay_distinct(fixture_repo: Path) -> None:
    auth = _key_set(_branch_claims(fixture_repo, "agent-auth"))
    refresh = _key_set(_branch_claims(fixture_repo, "agent-refresh"))

    single = (
        "test_fix",
        "test::tests/test_segment.py::TestSegmentSingle::test_rejects_empty",
    )
    long_text = (
        "test_fix",
        "test::tests/test_segment.py::TestSegmentLongText::test_rejects_empty",
    )
    assert single in auth
    assert long_text in refresh
    assert single != long_text
    assert single not in refresh
    assert long_text not in auth


def test_parametrized_test_maps_to_one_definition_key(fixture_repo: Path) -> None:
    claims = _branch_claims(fixture_repo, "agent-auth")

    width_claims = [c for c in claims if "test_split_width" in c.key]
    assert len(width_claims) == 1, [c.key for c in width_claims]
    assert width_claims[0].key == (
        "test::tests/test_segment.py::test_split_width"
    )
    assert "[" not in width_claims[0].key
    assert all("[" not in c.key for c in claims if c.kind == "test_fix")


def test_migration_revision_comes_from_file_body(fixture_repo: Path) -> None:
    date_first = _branch_claims(fixture_repo, "agent-migrate-a")
    revision_first = _branch_claims(fixture_repo, "agent-migrate-b")

    assert [(c.kind, c.key) for c in date_first] == [
        ("migration_add", "migration::migrations/versions::1dd9fa5b38ff")
    ]
    assert [(c.kind, c.key) for c in revision_first] == [
        ("migration_add", "migration::migrations/versions::00bacef91f18")
    ]

    # The date-first filename would yield a longer stem, and the
    # revision-first filename carries a different prefix than the revision.
    assert date_first[0].path.endswith(
        "2024_07_24_1113-1dd9fa5b38ff_add_token_scope.py"
    )
    assert revision_first[0].path.endswith(
        "0335b1eb9c40_add_batch_item_id_to_messages.py"
    )
    for claim in date_first + revision_first:
        assert "down_revision=base00000000" in claim.sig


def test_root_migration_renders_explicit_null_parent() -> None:
    """A declared ``down_revision = None`` is a parent value, not a blank."""
    change = diff.FileChange(
        path="migrations/versions/a0000000_init.py", status="A"
    )
    root = claims_mod._migration_claims(
        "main",
        "agent-root",
        change,
        'revision = "a0000000"\ndown_revision = None\n',
        ".py",
    )[0]
    assert root.sig == "revision=a0000000 down_revision=None"

    # A file that never declares the field keeps no parent segment.
    bare = claims_mod._migration_claims(
        "main", "agent-bare", change, 'revision = "a0000000"\n', ".py"
    )[0]
    assert "down_revision=" not in bare.sig


def test_annotated_alembic_template_reads_body_metadata() -> None:
    """The stock template annotates its globals; those are still assignments."""
    src = (
        '"""add token scope\n\n'
        "Revision ID: 1dd9fa5b38ff\n"
        "Revises: base00000000\n"
        '"""\n\n'
        "from typing import Sequence, Union\n\n"
        'revision: str = "1dd9fa5b38ff"\n'
        'down_revision: Union[str, None] = "base00000000"\n'
        "branch_labels: Union[str, Sequence[str], None] = None\n"
        "depends_on: Union[str, Sequence[str], None] = None\n\n\n"
        "def upgrade() -> None:\n    pass\n"
    )
    change = diff.FileChange(
        path="migrations/versions/2024_07_24_1113-1dd9fa5b38ff_add_token_scope.py",
        status="A",
    )
    claim = claims_mod._migration_claims(
        "main", "agent-migrate", change, src, ".py"
    )[0]

    assert claim.key == "migration::migrations/versions::1dd9fa5b38ff"
    assert claim.sig == "revision=1dd9fa5b38ff down_revision=base00000000"


def test_annotated_multi_parent_revision_reads_every_parent() -> None:
    src = (
        "from typing import Sequence, Union\n\n"
        'revision: str = "ccc333"\n'
        'down_revision: Union[str, Sequence[str], None] = ("aaa111", "bbb222")\n'
    )
    change = diff.FileChange(
        path="migrations/versions/ccc333_merge_heads.py", status="A"
    )
    claim = claims_mod._migration_claims("main", "agent-merge", change, src, ".py")[0]

    assert claim.sig == "revision=ccc333 down_revision=aaa111,bbb222"


def test_sql_migration_falls_back_to_filename_stem() -> None:
    change = diff.FileChange(
        path="migrations/versions/add_token_scope.sql", status="A"
    )
    claim = claims_mod._migration_claims(
        "main", "agent-sql", change, "ALTER TABLE tokens ADD scope TEXT;", ".sql"
    )[0]

    assert claim.key == "migration::migrations/versions::add_token_scope"
    assert claim.sig == "revision=add_token_scope (filename stem)"


def test_dep_and_symbol_claims(fixture_repo: Path) -> None:
    deps_a = {claim.kind: claim for claim in _branch_claims(fixture_repo, "agent-deps-a")}
    deps_b = {claim.kind: claim for claim in _branch_claims(fixture_repo, "agent-deps-b")}

    assert deps_a["dep_bump"].key == "dep::pyproject.toml::httpx"
    assert deps_a["dep_bump"].sig == ">=0.27,<0.28 -> >=0.28,<0.29"
    assert deps_b["dep_bump"].sig == ">=0.27,<0.28 -> >=0.29,<0.30"

    assert deps_a["symbol_add"].key == "symbol::python::bump_guard"
    assert deps_a["symbol_add"].path == "src/app/deps_a.py"
    assert deps_b["symbol_add"].path == "src/app/deps_b.py"


def test_claims_output_is_byte_identical(fixture_repo: Path) -> None:
    args = ["claims", "--repo", str(fixture_repo), "--branch", "agent-auth"]
    first = runner.invoke(app, args)
    second = runner.invoke(app, args)
    assert first.exit_code == 0, first.output
    assert second.exit_code == 0, second.output
    assert first.output == second.output

    document = ledger.load_yaml(first.output)
    assert document["branch"] == "agent-auth"
    assert document["base"] == "main"
    assert len(document["claims"]) == 3


def test_json_output_matches_yaml_claims(fixture_repo: Path) -> None:
    result = runner.invoke(
        app,
        ["claims", "--repo", str(fixture_repo), "--branch", "agent-refresh", "--format", "json"],
    )
    assert result.exit_code == 0, result.output
    document = json.loads(result.output)
    assert {item["key"] for item in document["claims"]} == {
        "test::tests/test_auth.py::test_token_refresh",
        "test::tests/test_segment.py::TestSegmentLongText::test_rejects_empty",
    }


def test_demo_pair_merges_cleanly(fixture_repo: Path) -> None:
    """The premise of the whole demo: git sees no conflict between the two."""
    proc = subprocess.run(
        [
            "git",
            "-C",
            str(fixture_repo),
            "merge-tree",
            "--write-tree",
            "agent-auth",
            "agent-refresh",
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


# --------------------------------------------------------------------------
# deletion-only hunks


_DECORATED_OLD = (
    "import pytest\n"
    "\n"
    "\n"
    '@pytest.mark.skip(reason="later")\n'
    "def test_token_refresh():\n"
    "    assert True\n"
)

_DECORATED_DROPPED = (
    "import pytest\n"
    "\n"
    "\n"
    "def test_token_refresh():\n"
    "    assert True\n"
)

_SEPARATED_OLD = (
    "def test_a():\n"
    "    assert True\n"
    "\n"
    "def test_b():\n"
    "    assert True\n"
)

_SEPARATED_BLANK_DELETED = (
    "def test_a():\n"
    "    assert True\n"
    "def test_b():\n"
    "    assert True\n"
)


def test_deletion_only_hunk_attributes_to_old_test_definition() -> None:
    change = diff.FileChange(
        path="tests/test_auth.py",
        status="M",
        hunks=[diff.Hunk(4, 1, 3, 0, "@@ -4 +3,0 @@")],
    )
    got = claims_mod._test_claims(
        "main", "drop-decorator", change, _DECORATED_DROPPED, _DECORATED_OLD
    )
    assert [claim.key for claim in got] == [
        "test::tests/test_auth.py::test_token_refresh"
    ]
    assert got[0].hunk == "@@ -4 +3,0 @@"


def test_new_side_body_edit_still_claims_test() -> None:
    edited = _DECORATED_OLD.replace("assert True", "assert False")
    change = diff.FileChange(
        path="tests/test_auth.py",
        status="M",
        hunks=[diff.Hunk(6, 1, 6, 1, "@@ -6 +6 @@")],
    )
    got = claims_mod._test_claims(
        "main", "edit-body", change, edited, _DECORATED_OLD
    )
    assert [claim.key for claim in got] == [
        "test::tests/test_auth.py::test_token_refresh"
    ]


def test_deletion_only_blank_line_does_not_claim_neighbouring_test() -> None:
    change = diff.FileChange(
        path="tests/test_seq.py",
        status="M",
        hunks=[diff.Hunk(3, 1, 2, 0, "@@ -3 +2,0 @@")],
    )
    got = claims_mod._test_claims(
        "main",
        "delete-blank",
        change,
        _SEPARATED_BLANK_DELETED,
        _SEPARATED_OLD,
    )
    assert got == []

    edited = _SEPARATED_OLD.replace("def test_a():\n    assert True", "def test_a():\n    assert False")
    change = diff.FileChange(
        path="tests/test_seq.py",
        status="M",
        hunks=[diff.Hunk(2, 1, 2, 1, "@@ -2 +2 @@")],
    )
    got = claims_mod._test_claims(
        "main", "edit-test-a", change, edited, _SEPARATED_OLD
    )
    assert [claim.key for claim in got] == ["test::tests/test_seq.py::test_a"]


# --------------------------------------------------------------------------
# parse failures


def test_syntax_error_raises_with_path_and_error_type() -> None:
    change = diff.FileChange(path="tests/test_auth.py", status="M")
    with pytest.raises(claims_mod.ClaimExtractionError) as excinfo:
        claims_mod._test_claims(
            "main",
            "agent-broken",
            change,
            "x = (\n",
            "def test_token_refresh():\n    assert True\n",
        )
    exc = excinfo.value
    assert exc.path == "tests/test_auth.py"
    assert exc.error_type == "SyntaxError"
    assert "tests/test_auth.py" in str(exc)


@pytest.mark.parametrize(
    ("path", "content", "error_type"),
    [
        ("pyproject.toml", '[project\nname = "fixture-app"\n', "TOMLDecodeError"),
        ("pyproject.toml", 'project = "fixture-app"\n', "TOMLStructureError"),
        (
            "pyproject.toml",
            '[project]\ndependencies = "httpx>=0.27"\n',
            "TOMLStructureError",
        ),
        ("package.json", '{"dependencies": {', "JSONDecodeError"),
        ("package.json", "[]", "JSONStructureError"),
        ("package.json", '{"dependencies": []}', "JSONStructureError"),
        (
            "go.mod",
            "module example.com/fixture\n\nrequire (\n    github.com/pkg/errors v0.9.1\n",
            "GoModParseError",
        ),
        ("go.mod", "this is not a go.mod file at all\n", "GoModParseError"),
        ("go.mod", "go 1.22\n", "GoModParseError"),
    ],
)
def test_malformed_manifest_raises_with_path_and_error_type(
    path: str, content: str, error_type: str
) -> None:
    with pytest.raises(claims_mod.ClaimExtractionError) as excinfo:
        claims_mod._parse_manifest(path, content)
    exc = excinfo.value
    assert exc.path == path
    assert exc.error_type == error_type
    assert path in str(exc)


def test_go_mod_accepts_module_without_requires() -> None:
    assert claims_mod._parse_go_mod(
        "module example.com/tool\n\ngo 1.22\n", "go.mod"
    ) == {}


def test_go_mod_parses_require_and_replace_directives() -> None:
    text = (
        "module example.com/tool\n"
        "\n"
        "go 1.22\n"
        "\n"
        "require (\n"
        "    github.com/pkg/errors v0.9.1 // indirect\n"
        ")\n"
        "\n"
        "require golang.org/x/sys v0.18.0\n"
        "\n"
        "replace github.com/old/dep => ../dep\n"
    )
    assert claims_mod._parse_go_mod(text, "go.mod") == {
        "github.com/pkg/errors": "v0.9.1",
        "golang.org/x/sys": "v0.18.0",
    }


def test_go_mod_accepts_tool_and_godebug_blocks() -> None:
    text = (
        "module example.com/tool\n"
        "\n"
        "go 1.24\n"
        "\n"
        "tool (\n"
        "    example.com/tool/cmd/helper\n"
        ")\n"
        "\n"
        "godebug (\n"
        "    default=go1.21\n"
        ")\n"
        "\n"
        "require (\n"
        "    github.com/spf13/cobra v1.9.0\n"
        ")\n"
    )
    assert claims_mod._parse_go_mod(text, "go.mod") == {
        "github.com/spf13/cobra": "v1.9.0",
    }


def _init_repo(path: Path, files: dict[str, str]) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "init", "-q", "-b", "main", str(path)],
        check=True,
        capture_output=True,
        text=True,
    )
    for relative, content in files.items():
        target = path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    subprocess.run(
        ["git", "-C", str(path), "add", "-A"],
        check=True,
        capture_output=True,
        text=True,
    )
    env = {
        **os.environ,
        "GIT_AUTHOR_DATE": "2026-01-01T00:00:00+0000",
        "GIT_COMMITTER_DATE": "2026-01-01T00:00:00+0000",
    }
    subprocess.run(
        [
            "git",
            "-C",
            str(path),
            "-c",
            "user.name=Fixture Bot",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "-q",
            "-m",
            "base fixture",
        ],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return path


def _commit_on_branch(repo: Path, branch: str, files: dict[str, str]) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "checkout", "-q", "main"],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "-C", str(repo), "checkout", "-q", "-b", branch],
        check=True,
        capture_output=True,
        text=True,
    )
    for relative, content in files.items():
        target = repo / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    subprocess.run(
        ["git", "-C", str(repo), "add", "-A"],
        check=True,
        capture_output=True,
        text=True,
    )
    env = {
        **os.environ,
        "GIT_AUTHOR_DATE": "2026-01-08T00:00:00+0000",
        "GIT_COMMITTER_DATE": "2026-01-08T00:00:00+0000",
    }
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=Broken Bot",
            "-c",
            "user.email=broken@example.invalid",
            "commit",
            "-q",
            "-m",
            "add broken fixture content",
        ],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )


def test_scan_and_claims_fail_loudly_on_syntax_error(repo_copy: Path) -> None:
    base = (repo_copy / "tests" / "test_auth.py").read_text(encoding="utf-8")
    _commit_on_branch(
        repo_copy, "agent-broken", {"tests/test_auth.py": base + "\nx = (\n"}
    )

    claims_result = runner.invoke(
        app, ["claims", "--repo", str(repo_copy), "--branch", "agent-broken"]
    )
    assert claims_result.exit_code == 2
    assert "tests/test_auth.py" in claims_result.output
    assert "SyntaxError" in claims_result.output

    scan_result = runner.invoke(
        app,
        [
            "scan",
            "--repo",
            str(repo_copy),
            "--base",
            "main",
            "--branch",
            "agent-broken",
            "--branch",
            "agent-auth",
        ],
    )
    assert scan_result.exit_code == 2
    assert "tests/test_auth.py" in scan_result.output
    assert "SyntaxError" in scan_result.output
    assert not (repo_copy / ".premerge" / "ledger.yaml").exists()

    gate_result = runner.invoke(app, ["gate", "--repo", str(repo_copy)])
    assert gate_result.exit_code != 0


@pytest.mark.parametrize(
    ("relative", "content", "error_type"),
    [
        (
            "pyproject.toml",
            '[project\nname = "fixture-app"\n',
            "TOMLDecodeError",
        ),
        (
            "pyproject.toml",
            'project = "fixture-app"\n',
            "TOMLStructureError",
        ),
        ("package.json", '{"dependencies": {', "JSONDecodeError"),
        ("package.json", "[]", "JSONStructureError"),
        (
            "go.mod",
            "module example.com/fixture\n\nrequire (\n    github.com/pkg/errors v0.9.1\n",
            "GoModParseError",
        ),
        ("go.mod", "this is not a go.mod file at all\n", "GoModParseError"),
    ],
)
def test_scan_fails_loudly_on_malformed_manifest(
    repo_copy: Path, relative: str, content: str, error_type: str
) -> None:
    _commit_on_branch(repo_copy, "agent-bad-manifest", {relative: content})
    result = runner.invoke(
        app,
        [
            "scan",
            "--repo",
            str(repo_copy),
            "--base",
            "main",
            "--branch",
            "agent-bad-manifest",
        ],
    )
    assert result.exit_code == 2
    assert relative in result.output
    assert error_type in result.output
    assert not (repo_copy / ".premerge" / "ledger.yaml").exists()


def test_claims_accept_valid_go_mod_with_tool_and_godebug_blocks(
    repo_copy: Path,
) -> None:
    text = (
        "module example.com/fixture\n"
        "\n"
        "go 1.24\n"
        "\n"
        "tool (\n"
        "    example.com/fixture/cmd/helper\n"
        ")\n"
        "\n"
        "godebug (\n"
        "    default=go1.21\n"
        ")\n"
        "\n"
        "require github.com/spf13/cobra v1.9.0\n"
    )
    _commit_on_branch(repo_copy, "agent-go-mod", {"go.mod": text})
    result = runner.invoke(
        app,
        ["claims", "--repo", str(repo_copy), "--branch", "agent-go-mod"],
    )
    assert result.exit_code == 0, result.output
    assert "dep::go.mod::github.com/spf13/cobra" in result.output


# --------------------------------------------------------------------------
# UTF-8 BOM decoding


@pytest.mark.parametrize("bom", [True, False])
def test_bom_prefixed_test_fix_collides_and_blocks_gate(
    tmp_path: Path, bom: bool
) -> None:
    base = (
        "from app.auth import refresh_token\n\n\n"
        "def test_token_refresh():\n    assert True\n"
    )
    agent_a = (
        ("\ufeff" if bom else "")
        + "from app.auth import refresh_token\n\n\n"
        "def test_token_refresh():\n    assert 2 == 2\n"
    )
    agent_b = (
        "from app.auth import refresh_token\n\n\n"
        "def test_token_refresh():\n    assert 3 == 3\n"
    )
    repo = _init_repo(tmp_path / "repo", {"tests/test_auth.py": base})
    _commit_on_branch(repo, "agent-a", {"tests/test_auth.py": agent_a})
    _commit_on_branch(repo, "agent-b", {"tests/test_auth.py": agent_b})

    claims_result = runner.invoke(
        app,
        ["claims", "--repo", str(repo), "--branch", "agent-a", "--format", "json"],
    )
    assert claims_result.exit_code == 0, claims_result.output
    assert any(
        item["kind"] == "test_fix"
        and item["key"] == "test::tests/test_auth.py::test_token_refresh"
        for item in json.loads(claims_result.output)["claims"]
    )

    scan_result = runner.invoke(
        app,
        [
            "scan",
            "--repo",
            str(repo),
            "--base",
            "main",
            "--branch",
            "agent-a",
            "--branch",
            "agent-b",
        ],
    )
    assert scan_result.exit_code == 0, scan_result.output
    data = ledger.load_ledger(repo)
    assert data is not None
    collisions = [
        collision
        for collision in data["collisions"]
        if collision["kind"] == "test_fix"
    ]
    assert len(collisions) == 1
    assert collisions[0]["severity"] == "hard"
    assert collisions[0]["key"] == "test::tests/test_auth.py::test_token_refresh"
    assert collisions[0]["claims"] == ["agent-a", "agent-b"]

    gate_result = runner.invoke(app, ["gate", "--repo", str(repo)])
    assert gate_result.exit_code == 1
    assert "BLOCKING" in gate_result.output
    assert "test::tests/test_auth.py::test_token_refresh" in gate_result.output


def test_file_at_strips_utf8_bom(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo", {"bom.py": "\ufeffvalue = 1\n"})
    assert diff.file_at(repo, "main", "bom.py") == "value = 1\n"


def test_bom_prefixed_manifest_and_sources_yield_claims(tmp_path: Path) -> None:
    base_pyproject = (
        '[project]\nname = "bom-app"\nversion = "0.1.0"\n'
        'requires-python = ">=3.12"\ndependencies = ["httpx>=0.27,<0.28"]\n'
    )
    bom_pyproject = (
        "\ufeff"
        + '[project]\nname = "bom-app"\nversion = "0.1.0"\n'
        'requires-python = ">=3.12"\ndependencies = ["httpx>=0.28,<0.29"]\n'
    )
    repo = _init_repo(
        tmp_path / "repo",
        {"pyproject.toml": base_pyproject, "src/app/__init__.py": ""},
    )
    _commit_on_branch(
        repo,
        "agent-bom",
        {
            "pyproject.toml": bom_pyproject,
            "migrations/versions/bom_rev.py": (
                '\ufeffrevision = "bomrev000001"\n'
                'down_revision = "base00000000"\n'
            ),
            "src/app/bom_helper.py": (
                "\ufeffdef bom_helper():\n    return 1\n"
            ),
        },
    )

    claims = claims_mod.extract_claims(repo, "main", "agent-bom")
    deps = [claim for claim in claims if claim.kind == "dep_bump"]
    assert [(claim.key, claim.sig) for claim in deps] == [
        ("dep::pyproject.toml::httpx", ">=0.27,<0.28 -> >=0.28,<0.29")
    ]

    migrations = [claim for claim in claims if claim.kind == "migration_add"]
    assert len(migrations) == 1
    assert (
        migrations[0].key
        == "migration::migrations/versions::bomrev000001"
    )
    assert "down_revision=base00000000" in migrations[0].sig

    symbols = [claim for claim in claims if claim.kind == "symbol_add"]
    assert [(claim.key, claim.sig) for claim in symbols] == [
        ("symbol::python::bom_helper", "bom_helper")
    ]


# --------------------------------------------------------------------------
# C-quoted git paths and git-show failure distinction


def test_strip_diff_path_decodes_c_quoted_git_path() -> None:
    assert (
        diff._strip_diff_path('"b/tests/test_\\"q\\".py"')
        == 'tests/test_"q".py'
    )
    assert diff._strip_diff_path("b/tests/test_q.py") == "tests/test_q.py"
    assert diff._strip_diff_path("/dev/null") == ""


def test_c_quoted_path_yields_claims_and_collision(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo", {"README.md": "fixture\n"})
    quoted_path = 'tests/test_"q".py'
    _commit_on_branch(
        repo,
        "a1",
        {quoted_path: "def test_q():\n    assert 1 == 1\n"},
    )
    _commit_on_branch(
        repo,
        "a2",
        {quoted_path: "def test_q():\n    assert 2 == 2\n"},
    )

    claims_result = runner.invoke(
        app, ["claims", "--repo", str(repo), "--branch", "a1"]
    )
    assert claims_result.exit_code == 0, claims_result.output
    assert 'test::tests/test_"q".py::test_q' in claims_result.output

    scan_result = runner.invoke(
        app,
        [
            "scan",
            "--repo",
            str(repo),
            "--base",
            "main",
            "--branch",
            "a1",
            "--branch",
            "a2",
        ],
    )
    assert scan_result.exit_code == 0, scan_result.output
    data = ledger.load_ledger(repo)
    assert data is not None
    hard = [
        collision
        for collision in data["collisions"]
        if collision["kind"] == "test_fix" and collision["severity"] == "hard"
    ]
    assert len(hard) == 1
    assert hard[0]["key"] == 'test::tests/test_"q".py::test_q'
    assert hard[0]["claims"] == ["a1", "a2"]

    gate_result = runner.invoke(app, ["gate", "--repo", str(repo)])
    assert gate_result.exit_code == 1
    assert "BLOCKING" in gate_result.output
    assert 'test::tests/test_"q".py::test_q' in gate_result.output


def test_file_at_distinguishes_absent_path_from_git_failure(
    tmp_path: Path,
) -> None:
    repo = _init_repo(
        tmp_path / "repo",
        {"tests/test_auth.py": "def test_token_refresh():\n    assert True\n"},
    )
    assert diff.file_at(repo, "main", "tests/test_auth.py") == (
        "def test_token_refresh():\n    assert True\n"
    )
    assert diff.file_at(repo, "main", "tests/missing.py") is None

    with pytest.raises(diff.GitError) as excinfo:
        diff.file_at(repo, "deadbeef" * 5, "tests/test_auth.py")
    assert "tests/test_auth.py" in str(excinfo.value)

    blob = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "main:tests/test_auth.py"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    object_path = repo / ".git" / "objects" / blob[:2] / blob[2:]
    assert object_path.exists()
    object_path.unlink()

    with pytest.raises(diff.GitError) as excinfo:
        diff.file_at(repo, "main", "tests/test_auth.py")
    assert "tests/test_auth.py" in str(excinfo.value)
