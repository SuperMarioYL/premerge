#!/usr/bin/env bash
# Build the deterministic git fixture used by the demo and the test suite.
#
# Six branches hang off `main`:
#   agent-auth      fixes a module-level test, a class-qualified test, and a
#                   parametrized test definition
#   agent-refresh   fixes the same module-level test from another line, plus a
#                   different class-qualified test
#   agent-migrate-a adds an Alembic revision using the date-first filename
#                   template
#   agent-migrate-b adds an Alembic revision with another hash but the same
#                   down_revision (two heads)
#   agent-deps-a    bumps httpx and adds bump_guard() under src/app/deps_a.py
#   agent-deps-b    bumps httpx differently and adds bump_guard() under
#                   src/app/deps_b.py
#
# Every commit pins author/committer dates and identity, so rebuilding the
# repo produces the same commit hashes.
set -euo pipefail

TARGET="${1:-${TMPDIR:-/tmp}/premerge-fixture}"
case "$TARGET" in
  ""|"/"|".")
    echo "refusing to build the fixture into '$TARGET'" >&2
    exit 2
    ;;
esac

rm -rf "$TARGET"
mkdir -p "$TARGET"
git init -q -b main "$TARGET"
cd "$TARGET"

commit() {
  local message="$1" date="$2"
  git add -A
  GIT_AUTHOR_DATE="$date" GIT_COMMITTER_DATE="$date" \
    git -c user.name="Fixture Bot" -c user.email="fixture@example.invalid" \
        -c commit.gpgsign=false commit -q -m "$message"
}

write() {
  mkdir -p "$(dirname "$1")"
  cat > "$1"
}

write pyproject.toml <<'EOF'
[project]
name = "fixture-app"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = [
    "httpx>=0.27,<0.28",
    "pyyaml>=6.0,<7",
]
EOF

write src/app/__init__.py <<'EOF'
EOF

write src/app/auth.py <<'EOF'
"""Token refresh helpers exercised by the fixture tests."""

ATTEMPTS = 2


def refresh_token(seed: str, attempts: int = ATTEMPTS) -> list[str]:
    tokens = []
    for step in range(attempts + 1):
        tokens.append(f"{seed}-{step}")
    return tokens
EOF

write src/app/segment.py <<'EOF'
"""Text segmentation used by the fixture tests."""


def split_width(text: str, width: int) -> list[str]:
    if not text:
        raise ValueError("text must not be empty")
    if width < 1:
        raise ValueError("width must be positive")
    return [text[index : index + width] for index in range(0, len(text), width)]
EOF

write tests/test_auth.py <<'EOF'
from app.auth import refresh_token


def test_token_refresh():
    tokens = refresh_token("seed", attempts=2)
    assert len(tokens) == 3

    # first hop must stay pinned to the seed
    assert tokens[0] == "seed-0"

    # middle hop is unchanged fixture filler
    assert tokens[1] == "seed-1"

    # the shape is stable across hops
    assert all(token.startswith("seed-") for token in tokens)

    # last hop carries the refreshed credential
    assert tokens[-1] == "seed-2"
EOF

write tests/test_segment.py <<'EOF'
import pytest

from app.segment import split_width


class TestSegmentSingle:
    def test_rejects_empty(self):
        with pytest.raises(ValueError):
            split_width("", 3)


class TestSegmentLongText:
    def test_rejects_empty(self):
        with pytest.raises(ValueError, match="empty"):
            split_width("", 7)


@pytest.mark.parametrize(
    "text,width,expected",
    [
        ("abcdef", 3, ["abc", "def"]),
        ("abcdefg", 3, ["abc", "def", "g"]),
    ],
)
def test_split_width(text, width, expected):
    assert split_width(text, width) == expected
EOF

write migrations/versions/base00000000_init.py <<'EOF'
"""create the base schema

Revision ID: base00000000
Revises:
"""

revision = "base00000000"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
EOF

commit "initial fixture app" "2026-01-01T00:00:00+0000"

# --------------------------------------------------------------------------
# agent-auth: two test definitions in one file plus a parametrized row.
git checkout -q -b agent-auth main
write tests/test_auth.py <<'EOF'
from app.auth import refresh_token


def test_token_refresh():
    tokens = refresh_token("seed", attempts=2)
    assert len(tokens) == 3

    # first hop must stay pinned to the seed
    assert tokens[0] == "seed-base"

    # middle hop is unchanged fixture filler
    assert tokens[1] == "seed-1"

    # the shape is stable across hops
    assert all(token.startswith("seed-") for token in tokens)

    # last hop carries the refreshed credential
    assert tokens[-1] == "seed-2"
EOF
write tests/test_segment.py <<'EOF'
import pytest

from app.segment import split_width


class TestSegmentSingle:
    def test_rejects_empty(self):
        with pytest.raises(ValueError, match="must not be empty"):
            split_width("", 3)


class TestSegmentLongText:
    def test_rejects_empty(self):
        with pytest.raises(ValueError, match="empty"):
            split_width("", 7)


@pytest.mark.parametrize(
    "text,width,expected",
    [
        ("abcdef", 2, ["ab", "cd", "ef"]),
        ("abcdefg", 3, ["abc", "def", "g"]),
    ],
)
def test_split_width(text, width, expected):
    assert split_width(text, width) == expected
EOF
commit "harden token refresh and segment assertions" "2026-01-02T00:00:00+0000"
git checkout -q main

# --------------------------------------------------------------------------
# agent-refresh: the same module-level test, a different line.
git checkout -q -b agent-refresh main
write tests/test_auth.py <<'EOF'
from app.auth import refresh_token


def test_token_refresh():
    tokens = refresh_token("seed", attempts=2)
    assert len(tokens) == 3

    # first hop must stay pinned to the seed
    assert tokens[0] == "seed-0"

    # middle hop is unchanged fixture filler
    assert tokens[1] == "seed-1"

    # the shape is stable across hops
    assert all(token.startswith("seed-") for token in tokens)

    # last hop carries the refreshed credential
    assert tokens[-1] == "seed-final"
EOF
write tests/test_segment.py <<'EOF'
import pytest

from app.segment import split_width


class TestSegmentSingle:
    def test_rejects_empty(self):
        with pytest.raises(ValueError):
            split_width("", 3)


class TestSegmentLongText:
    def test_rejects_empty(self):
        with pytest.raises(ValueError, match="empty string"):
            split_width("", 7)


@pytest.mark.parametrize(
    "text,width,expected",
    [
        ("abcdef", 3, ["abc", "def"]),
        ("abcdefg", 3, ["abc", "def", "g"]),
    ],
)
def test_split_width(text, width, expected):
    assert split_width(text, width) == expected
EOF
commit "accept refreshed credentials on the final hop" "2026-01-03T00:00:00+0000"
git checkout -q main

# --------------------------------------------------------------------------
# agent-migrate-a: gpustack-style date-first filename.
git checkout -q -b agent-migrate-a main
write migrations/versions/2024_07_24_1113-1dd9fa5b38ff_add_token_scope.py <<'EOF'
"""add token scope

Revision ID: 1dd9fa5b38ff
Revises: base00000000
"""

revision = "1dd9fa5b38ff"
down_revision = "base00000000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
EOF
commit "add token scope migration" "2026-01-04T00:00:00+0000"
git checkout -q main

# --------------------------------------------------------------------------
# agent-migrate-b: revision-first filename whose prefix is not the revision.
git checkout -q -b agent-migrate-b main
write migrations/versions/0335b1eb9c40_add_batch_item_id_to_messages.py <<'EOF'
"""add batch item id to messages

The autogenerated filename kept its original 0335b1eb9c40 prefix while the
revision was squashed into 00bacef91f18; the in-file literal is authoritative.

Revision ID: 00bacef91f18
Revises: base00000000
"""

revision = "00bacef91f18"
down_revision = "base00000000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
EOF
commit "add batch item id migration" "2026-01-05T00:00:00+0000"
git checkout -q main

# --------------------------------------------------------------------------
# agent-deps-a: minor httpx bump plus a same-named helper.
git checkout -q -b agent-deps-a main
write pyproject.toml <<'EOF'
[project]
name = "fixture-app"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = [
    "httpx>=0.28,<0.29",
    "pyyaml>=6.0,<7",
]
EOF
write src/app/deps_a.py <<'EOF'
"""Dependency bump helper added by one agent."""


def bump_guard(version: str) -> bool:
    return version.startswith("0.")
EOF
commit "bump httpx and guard minor versions" "2026-01-06T00:00:00+0000"
git checkout -q main

# --------------------------------------------------------------------------
# agent-deps-b: a different httpx bump and a same-named helper elsewhere.
git checkout -q -b agent-deps-b main
write pyproject.toml <<'EOF'
[project]
name = "fixture-app"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = [
    "httpx>=0.29,<0.30",
    "pyyaml>=6.0,<7",
]
EOF
write src/app/deps_b.py <<'EOF'
"""Dependency bump helper added by the other agent."""


def bump_guard(version: str) -> bool:
    major = version.split(".", 1)[0]
    return major in {"0", "1"}
EOF
commit "bump httpx for the new client" "2026-01-07T00:00:00+0000"
git checkout -q main

echo "fixture ready: $TARGET"
git -C "$TARGET" branch --format='%(refname:short)' | sort
