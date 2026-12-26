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


def collision_id(
    kind: str,
    key: str,
    branches: Iterable[str],
    scope: str = "",
) -> str:
    """Stable short id for a collision, independent of input ordering.

    ``scope`` distinguishes collisions that share a kind/key and branch set
    but describe different work, such as the same symbol added at two paths.
    """
    material = "\x00".join([kind, key, *sorted(branches)])
    if scope:
        material += "\x00" + scope
    digest = hashlib.sha1(material.encode("utf-8")).hexdigest()
    return "c" + digest[:8]


def claim_fingerprint(claims: Iterable[Claim]) -> str:
    """Content hash of the claims that form one collision.

    The collision id stays keyed on (kind, key, branches) so a rescan keeps
    the same row identity, but a decision must not survive a branch rewrite
    that changed the colliding claims' path, line, hunk, or signature.
    """
    rows = sorted(
        "\x00".join(
            (claim.branch, claim.path, str(claim.line), claim.hunk, claim.sig)
        )
        for claim in claims
    )
    digest = hashlib.sha1("\x01".join(rows).encode("utf-8")).hexdigest()
    return digest[:16]


def _make(
    kind: str,
    key: str,
    branches: list[str],
    severity: str,
    group: Iterable[Claim],
    scope: str = "",
) -> dict[str, Any]:
    return {
        "id": collision_id(kind, key, branches, scope),
        "kind": kind,
        "key": key,
        "claims": sorted(branches),
        "severity": severity,
        "status": STATUS_OPEN,
        "fingerprint": claim_fingerprint(group),
    }


def _severity(kind: str, group: list[Claim]) -> str | None:
    branches = {claim.branch for claim in group}
    if len(branches) < 2:
        return None
    if kind == "dep_bump":
        # Same package, same spec is agreement, not a collision.
        return SOFT if len({claim.sig for claim in group}) > 1 else None
    return HARD


def _symbol_collisions(key: str, group: list[Claim]) -> list[dict[str, Any]]:
    """Grade ``symbol_add`` per path so unrelated branches cannot dilute it.

    Two branches adding the same name at the same path intend the same
    helper: hard, and it stays hard however many other branches exist. The
    same name at different paths is only worth a warning, so those members
    also produce one soft collision for the group.
    """
    by_path: dict[str, list[Claim]] = defaultdict(list)
    for claim in group:
        by_path[claim.path].append(claim)

    collisions: list[dict[str, Any]] = []
    branches: set[str] = set()
    for path, path_group in sorted(by_path.items()):
        path_branches = sorted({claim.branch for claim in path_group})
        branches.update(path_branches)
        if len(path_branches) >= 2:
            collisions.append(
                _make("symbol_add", key, path_branches, HARD, path_group, scope=path)
            )
    if len(by_path) > 1 and len(branches) >= 2:
        collisions.append(_make("symbol_add", key, sorted(branches), SOFT, group))
    return collisions


def build_collisions(claims: Iterable[Claim]) -> list[dict[str, Any]]:
    claims = list(claims)

    grouped: dict[tuple[str, str], list[Claim]] = defaultdict(list)
    for claim in claims:
        grouped[(claim.kind, claim.key)].append(claim)

    collisions: list[dict[str, Any]] = []
    covered: set[tuple[str, frozenset[str]]] = set()

    for (kind, key), group in sorted(grouped.items()):
        if kind == "symbol_add":
            collisions.extend(_symbol_collisions(key, group))
            continue
        severity = _severity(kind, group)
        if severity is None:
            continue
        branches = sorted({claim.branch for claim in group})
        collisions.append(_make(kind, key, branches, severity, group))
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
        collisions.append(_make("migration_add", key, branches, HARD, group))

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
