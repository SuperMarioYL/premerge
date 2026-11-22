"""Group claims into collisions and decide what blocks a merge.

Two claims collide when they normalize to the same ``(kind, key)``. Changing
the same test definition, adding the same Alembic revision, or adding one
symbol twice is hard: merging leaves duplicated or forked work. Divergent
dependency specs and same-named symbols in different files are soft: worth a
look, not a block.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from pathlib import PurePosixPath
from typing import Any, Iterable

from .claims import Claim
from .ledger import STATUS_DECIDED, STATUS_OPEN

HARD = "hard"
SOFT = "soft"

_DOWN_REVISION_RE = re.compile(r"\bdown_revision=(\S+)")


def collision_id(kind: str, key: str, branches: Iterable[str]) -> str:
    """Stable short id for a collision, independent of input ordering."""
    material = "\x00".join([kind, key, *sorted(branches)])
    digest = hashlib.sha1(material.encode("utf-8")).hexdigest()
    return "c" + digest[:8]


def _make(
    kind: str,
    key: str,
    branches: list[str],
    severity: str,
) -> dict[str, Any]:
    return {
        "id": collision_id(kind, key, branches),
        "kind": kind,
        "key": key,
        "claims": sorted(branches),
        "severity": severity,
        "status": STATUS_OPEN,
    }


def _severity(kind: str, group: list[Claim]) -> str | None:
    branches = {claim.branch for claim in group}
    if len(branches) < 2:
        return None
    if kind == "dep_bump":
        # Same package, same spec is agreement, not a collision.
        return SOFT if len({claim.sig for claim in group}) > 1 else None
    if kind == "symbol_add":
        # Same file means the same helper added twice; different files means
        # two names that happen to match, which is only worth a warning.
        paths = {claim.path for claim in group}
        return HARD if len(paths) == 1 else SOFT
    return HARD


def build_collisions(claims: Iterable[Claim]) -> list[dict[str, Any]]:
    claims = list(claims)

    grouped: dict[tuple[str, str], list[Claim]] = defaultdict(list)
    for claim in claims:
        grouped[(claim.kind, claim.key)].append(claim)

    collisions: list[dict[str, Any]] = []
    covered: set[tuple[str, frozenset[str]]] = set()

    for (kind, key), group in sorted(grouped.items()):
        severity = _severity(kind, group)
        if severity is None:
            continue
        branches = sorted({claim.branch for claim in group})
        collisions.append(_make(kind, key, branches, severity))
        covered.add((kind, frozenset(branches)))

    # Alembic forks: different revision hashes hung off one parent still
    # create two heads, so they collide even though their keys differ.
    by_parent: dict[tuple[str, str], list[Claim]] = defaultdict(list)
    for claim in claims:
        if claim.kind != "migration_add":
            continue
        match = _DOWN_REVISION_RE.search(claim.sig)
        if not match:
            continue
        directory = str(PurePosixPath(claim.path).parent)
        by_parent[(directory, match.group(1))].append(claim)

    for (directory, parent), group in sorted(by_parent.items()):
        branches = sorted({claim.branch for claim in group})
        if len(branches) < 2 or len({claim.key for claim in group}) < 2:
            continue
        if ("migration_add", frozenset(branches)) in covered:
            continue
        key = f"migration::{directory}::down_revision={parent}"
        collisions.append(_make("migration_add", key, branches, HARD))

    collisions.sort(
        key=lambda c: (
            0 if c["severity"] == HARD else 1,
            c["kind"],
            c["key"],
            c["id"],
        )
    )
    return collisions


def apply_decisions(
    collisions: Iterable[dict[str, Any]],
    decisions: Iterable[dict[str, Any]],
) -> None:
    decided = {row.get("collision_id") for row in decisions}
    for collision in collisions:
        collision["status"] = (
            STATUS_DECIDED if collision["id"] in decided else STATUS_OPEN
        )


def blockers(collisions: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        collision
        for collision in collisions
        if collision["severity"] == HARD and collision["status"] != STATUS_DECIDED
    ]


def warnings(collisions: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        collision
        for collision in collisions
        if collision["severity"] == SOFT and collision["status"] != STATUS_DECIDED
    ]


def counts(collisions: Iterable[dict[str, Any]]) -> dict[str, int]:
    collisions = list(collisions)
    decided = sum(1 for c in collisions if c["status"] == STATUS_DECIDED)
    hard = sum(1 for c in collisions if c["severity"] == HARD)
    return {
        "total": len(collisions),
        "hard": hard,
        "soft": len(collisions) - hard,
        "decided": decided,
        "blocking": len(blockers(collisions)),
    }
