"""Presentation: the terminal board, per-collision detail, and the report.

Rendering is dependency-free plain text; the rich table is only used when a
real terminal is attached. The markdown report is what a reviewer pastes into
a pull request.
"""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any

from . import collide
from .ledger import decision_for


def _columns(ledger: dict[str, Any]) -> list[str]:
    return list(ledger.get("scan", {}).get("branches", []))


def _fork_key(key: str) -> tuple[str, str] | None:
    """Split ``migration::<dir>::down_revision=<rev>`` into its two parts."""
    if not key.startswith("migration::") or "::down_revision=" not in key:
        return None
    rest = key[len("migration::") :]
    directory, _, parent = rest.partition("::down_revision=")
    return directory, parent


def claim_rows(ledger: dict[str, Any], collision: dict[str, Any]) -> list[dict]:
    """The claims behind one collision, not every claim of that kind."""
    branches = set(collision.get("claims", []))
    kind = collision["kind"]
    fork = _fork_key(collision["key"])
    rows: list[dict] = []
    for claim in ledger.get("claims", []):
        if claim.get("branch") not in branches or claim.get("kind") != kind:
            continue
        if fork is None:
            if claim.get("key") != collision["key"]:
                continue
        else:
            directory, parent = fork
            if str(PurePosixPath(claim["path"]).parent) != directory:
                continue
            if f"down_revision={parent}" not in claim.get("sig", ""):
                continue
        rows.append(claim)
    return sorted(rows, key=lambda claim: (claim["branch"], claim["path"]))


def _decision_line(ledger: dict[str, Any], collision: dict[str, Any]) -> str:
    decision = decision_for(ledger, collision["id"])
    if decision is None:
        if collision.get("reconfirm"):
            return (
                f"decision: {collision['status']} "
                "(claims changed since the prior decision; re-confirmation required)"
            )
        return f"decision: {collision['status']}"
    winner = decision.get("winner") or "-"
    note = decision.get("note") or ""
    line = f"decision: {collision['status']} {decision['choose']} winner={winner}"
    if note:
        line += f"  note: {note}"
    return line


def summary_line(ledger: dict[str, Any]) -> str:
    tallies = collide.counts(ledger.get("collisions", []))
    return (
        f"{tallies['total']} collision{'s' if tallies['total'] != 1 else ''}, "
        f"{tallies['decided']} decided, "
        f"{tallies['blocking']} blocking"
    )


def plain_board(ledger: dict[str, Any]) -> str:
    collisions = ledger.get("collisions", [])
    lines: list[str] = []
    if not collisions:
        lines.append("no collisions")
    for collision in collisions:
        lines.append(
            f"COLLISION {collision['severity']:<4}  "
            f"{collision['kind']:<13}  {collision['key']}"
        )
        for claim in claim_rows(ledger, collision):
            location = f"{claim['path']}:{claim['line']}"
            lines.append(
                f"  {claim['branch']:<14} {location}  {claim['hunk']}".rstrip()
            )
        lines.append("  " + _decision_line(ledger, collision))
    lines.append(summary_line(ledger))
    return "\n".join(lines)


def plain_collision(ledger: dict[str, Any], collision: dict[str, Any]) -> str:
    lines = [
        f"collision {collision['id']}",
        f"  kind:     {collision['kind']}",
        f"  key:      {collision['key']}",
        f"  severity: {collision['severity']}",
        f"  status:   {collision['status']}",
        "  claims:",
    ]
    for claim in claim_rows(ledger, collision):
        detail = f"{claim['branch']:<14} {claim['path']}:{claim['line']}  {claim['hunk']}"
        sig = claim.get("sig") or ""
        if sig and sig not in claim["hunk"]:
            detail += f"  {sig}"
        lines.append("    " + detail.rstrip())
    lines.append("  " + _decision_line(ledger, collision))
    return "\n".join(lines)


def _escape_cell(value: object) -> str:
    return str(value).replace("|", "\\|")


def render_report(ledger: dict[str, Any]) -> str:
    base = ledger.get("scan", {}).get("base", "")
    branches = _columns(ledger)
    collisions = ledger.get("collisions", [])
    tallies = collide.counts(collisions)

    lines = [
        "# Premerge collision report",
        "",
        f"- base: `{base}`",
        "- branches: " + ", ".join(f"`{branch}`" for branch in branches),
        "",
        "## Collision matrix",
        "",
    ]

    header = ["severity", "kind", "key", *branches, "status"]
    lines.append("| " + " | ".join(_escape_cell(cell) for cell in header) + " |")
    lines.append("| " + " | ".join("---" for _ in header) + " |")
    for collision in collisions:
        per_branch: dict[str, dict] = {}
        for claim in claim_rows(ledger, collision):
            per_branch[claim["branch"]] = claim
        cells = [
            collision["severity"],
            collision["kind"],
            f"`{collision['key']}`",
        ]
        for branch in branches:
            claim = per_branch.get(branch)
            cells.append(f"L{claim['line']}" if claim else "—")
        status = collision["status"]
        decision = decision_for(ledger, collision["id"])
        if decision:
            status = f"{status} ({decision['choose']})"
        elif collision.get("reconfirm"):
            status = f"{status} (re-confirm)"
        cells.append(status)
        lines.append("| " + " | ".join(_escape_cell(cell) for cell in cells) + " |")

    if not collisions:
        lines.append("| — | — | no collisions | " + " | ".join("—" for _ in branches) + " | — |")

    lines.extend(["", "## Decisions", ""])
    if ledger.get("decisions"):
        for decision in ledger.get("decisions", []):
            winner = decision.get("winner") or "-"
            note = decision.get("note") or ""
            entry = (
                f"- `{decision['collision_id']}` **{decision['choose']}**"
                f" (winner: `{winner}`)"
            )
            if note:
                entry += f" — {note}"
            lines.append(entry)
    else:
        lines.append("- none recorded")

    lines.extend(
        [
            "",
            "## Summary",
            "",
            f"{tallies['total']} collision{'s' if tallies['total'] != 1 else ''} · "
            f"{tallies['hard']} hard · {tallies['soft']} soft · "
            f"{tallies['decided']} decided · {tallies['blocking']} blocking",
            "",
        ]
    )
    return "\n".join(lines)


def rich_board(ledger: dict[str, Any]):
    """A rich table for interactive terminals."""
    from rich.table import Table

    table = Table(title="Premerge collision board", show_lines=False)
    table.add_column("severity", no_wrap=True)
    table.add_column("kind", no_wrap=True)
    table.add_column("key", overflow="fold")
    table.add_column("branches", overflow="fold")
    table.add_column("status", no_wrap=True)
    for collision in ledger.get("collisions", []):
        table.add_row(
            collision["severity"],
            collision["kind"],
            collision["key"],
            ", ".join(collision.get("claims", [])),
            collision["status"],
        )
    return table


def pending(ledger: dict[str, Any]) -> list[dict[str, Any]]:
    """Unresolved collisions, hard first, then by kind/key."""
    rows = [
        collision
        for collision in ledger.get("collisions", [])
        if collision["status"] != "DECIDED"
    ]
    return sorted(
        rows,
        key=lambda c: (0 if c["severity"] == "hard" else 1, c["kind"], c["key"]),
    )
