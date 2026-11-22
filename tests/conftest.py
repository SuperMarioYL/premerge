"""Shared fixtures: build the demo repository once per test session."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_SCRIPT = ROOT / "demo" / "fixture" / "make_fixture.sh"
EXPECTATIONS = ROOT / "demo" / "fixture" / "expected_claims.yaml"


@pytest.fixture(scope="session")
def fixture_repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    target = tmp_path_factory.mktemp("fixture") / "repo"
    subprocess.run(
        ["bash", str(FIXTURE_SCRIPT), str(target)],
        check=True,
        capture_output=True,
        text=True,
    )
    return target


@pytest.fixture
def repo_copy(fixture_repo: Path, tmp_path: Path) -> Path:
    """A private copy, for tests that write .premerge/ into the repo."""
    target = tmp_path / "repo"
    shutil.copytree(fixture_repo, target, symlinks=True)
    return target
