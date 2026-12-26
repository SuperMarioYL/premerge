"""Command line surface: init, claims, scan, show, board, gate, report."""

from __future__ import annotations

import json
import sys
from importlib import metadata
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.prompt import Prompt

from . import __version__, board, claims as claims_mod, collide, diff, ledger

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Pre-merge intent-collision ledger for parallel coding agents.",
)


def _tool_version() -> str:
    """The installed distribution version, or the source-tree constant."""
    try:
        return metadata.version("premerge")
    except metadata.PackageNotFoundError:
        return __version__


def _show_version(value: bool) -> None:
    if value:
        typer.echo(_tool_version())
        raise typer.Exit()


@app.callback()
def _root(
    show_version: bool = typer.Option(
        False,
        "--version",
        callback=_show_version,
        is_eager=True,
        help="Print the installed version and exit.",
    ),
) -> None:
    pass


def _repo(path: Path) -> Path:
    try:
        return diff.resolve_repo(path)
    except diff.GitError as exc:
        _fail(str(exc))


def _fail(message: str, code: int = 2):
    typer.echo(f"premerge: {message}", err=True)
    raise typer.Exit(code=code)


def _claim_config(repo: Path) -> claims_mod.ClaimConfig:
    config = ledger.load_config(repo)
    enabled = frozenset(kind for kind, on in config["kinds"].items() if on)
    return claims_mod.ClaimConfig(kinds=enabled)


def _require_ledger(repo: Path) -> dict:
    data = ledger.load_ledger(repo)
    if data is None:
        _fail(f"no {ledger.LEDGER_NAME} yet — run `premerge scan` first")
    return data


def _claim_document(base: str, branch: str, claims: list[claims_mod.Claim]) -> dict:
    return {
        "branch": branch,
        "base": base,
        "claims": [claim.to_dict() for claim in claims],
    }


def _decision_context(repo: Path, winner: str) -> tuple[str, str]:
    by = diff.config_value(repo, "user.name", "unknown")
    try:
        at = diff.commit_iso(repo, winner)
    except diff.GitError:
        at = ""
    return by, at


def _parse_decide(raw: str) -> tuple[str, str, str]:
    if "=" not in raw:
        _fail(f"--decide expects <id>=keep|merge|drop, got {raw!r}")
    collision_id, value = raw.split("=", 1)
    collision_id = collision_id.strip()
    choose, _, winner = value.partition(":")
    choose = choose.strip()
    if not collision_id or choose not in ledger.DECISION_CHOICES:
        _fail(f"--decide expects <id>=keep|merge|drop, got {raw!r}")
    return collision_id, choose, winner.strip()


def _record(
    repo: Path,
    data: dict,
    collision: dict,
    choose: str,
    winner: str,
    note: str,
) -> None:
    if not winner:
        winner = sorted(collision.get("claims", []))[0]
    by, at = _decision_context(repo, winner)
    ledger.upsert_decision(
        data,
        collision_id=collision["id"],
        choose=choose,
        winner=winner,
        note=note,
        by=by,
        at=at,
    )
    ledger.save_ledger(repo, data)


@app.command()
def init(
    repo: Path = typer.Option(Path("."), "--repo", "-C", help="Repository root."),
    base: str = typer.Option("main", "--base", help="Default base branch."),
) -> None:
    """Write .premerge/config.yaml for this repository."""
    root = _repo(repo)
    path, created = ledger.init_config(root, base)
    relative = path.relative_to(root)
    if created:
        typer.echo(f"wrote {relative}")
        typer.echo(
            "next: premerge scan --base "
            f"{base} --branch <agent-a> --branch <agent-b>"
        )
    else:
        typer.echo(f"{relative} already exists; left unchanged")


@app.command()
def claims(
    branch: str = typer.Option(..., "--branch", "-b", help="Branch or commit to inspect."),
    base: Optional[str] = typer.Option(None, "--base", help="Base branch (default: config)."),
    repo: Path = typer.Option(Path("."), "--repo", "-C", help="Repository root."),
    fmt: str = typer.Option("yaml", "--format", help="yaml or json."),
    out: Optional[Path] = typer.Option(None, "--out", help="Write to a file instead of stdout."),
) -> None:
    """Print the normalized intent claims for one branch."""
    root = _repo(repo)
    base_rev = base or ledger.load_config(root)["base"]
    try:
        extracted = claims_mod.extract_claims(root, base_rev, branch, _claim_config(root))
    except (diff.GitError, claims_mod.ClaimExtractionError) as exc:
        _fail(str(exc))

    document = _claim_document(base_rev, branch, extracted)
    if fmt == "yaml":
        text = ledger.dump_yaml(document)
    elif fmt == "json":
        text = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
    else:
        _fail(f"unknown --format {fmt!r} (expected yaml or json)")

    if out is None:
        typer.echo(text, nl=False)
    else:
        out.write_text(text, encoding="utf-8")
        typer.echo(f"wrote {out}")


@app.command()
def scan(
    branch: list[str] = typer.Option([], "--branch", "-b", help="Branch to scan (repeatable)."),
    base: Optional[str] = typer.Option(None, "--base", help="Base branch (default: config)."),
    repo: Path = typer.Option(Path("."), "--repo", "-C", help="Repository root."),
    quiet: bool = typer.Option(False, "--quiet", "-q", help="Write the ledger without printing."),
) -> None:
    """Extract claims for N branches and write the collision ledger."""
    root = _repo(repo)
    base_rev = base or ledger.load_config(root)["base"]
    branches = sorted({item.strip() for item in branch if item.strip()})
    if not branches:
        _fail("at least one --branch is required")

    claim_config = _claim_config(root)
    extracted: list[claims_mod.Claim] = []
    for name in branches:
        try:
            extracted.extend(
                claims_mod.extract_claims(root, base_rev, name, claim_config)
            )
        except (diff.GitError, claims_mod.ClaimExtractionError) as exc:
            _fail(str(exc))

    collisions = collide.build_collisions(extracted)
    existing = ledger.load_ledger(root) or {}
    data = ledger.build_ledger(
        base=base_rev,
        branches=branches,
        claims=extracted,
        collisions=collisions,
        decisions=existing.get("decisions", []),
    )
    path = ledger.save_ledger(root, data)

    if not quiet:
        typer.echo(board.plain_board(data))
        typer.echo(f"ledger: {path.relative_to(root)}")


@app.command()
def show(
    collision_id: str = typer.Argument(..., help="Collision id from the board."),
    repo: Path = typer.Option(Path("."), "--repo", "-C", help="Repository root."),
) -> None:
    """Print one collision with both sides' locations."""
    root = _repo(repo)
    data = _require_ledger(root)
    for collision in data.get("collisions", []):
        if collision["id"] == collision_id:
            typer.echo(board.plain_collision(data, collision))
            return
    _fail(f"no collision {collision_id!r} in the ledger", code=1)


@app.command("board")
def board_command(
    decide: list[str] = typer.Option([], "--decide", help="<id>=keep|merge|drop[:winner] (repeatable)."),
    note: Optional[str] = typer.Option(None, "--note", help="One-line note stored with each decision."),
    repo: Path = typer.Option(Path("."), "--repo", "-C", help="Repository root."),
) -> None:
    """Record keep / merge / drop decisions, interactively or via flags."""
    root = _repo(repo)
    data = _require_ledger(root)

    if note is not None and not decide:
        _fail("--note requires at least one --decide")

    by_id = {collision["id"]: collision for collision in data.get("collisions", [])}

    for raw in decide:
        collision_id, choose, winner = _parse_decide(raw)
        collision = by_id.get(collision_id)
        if collision is None:
            _fail(f"no collision {collision_id!r} in the ledger")
        _record(root, data, collision, choose, winner, note or "")

    if not decide:
        pending = board.pending(data)
        if not pending:
            typer.echo("no unresolved collisions")
        elif sys.stdin.isatty():
            console = Console()
            console.print(board.rich_board(data))
            for collision in pending:
                typer.echo()
                typer.echo(board.plain_collision(data, collision))
                choose = Prompt.ask(
                    "decision",
                    choices=list(ledger.DECISION_CHOICES),
                    default="merge",
                )
                line = Prompt.ask("note", default="")
                _record(root, data, collision, choose, "", line)
        else:
            typer.echo(board.plain_board(data))
            typer.echo("non-interactive: pass --decide <id>=keep|merge|drop --note ...")

    typer.echo(board.plain_board(data))


@app.command()
def gate(
    repo: Path = typer.Option(Path("."), "--repo", "-C", help="Repository root."),
    quiet: bool = typer.Option(False, "--quiet", "-q", help="Only set the exit code."),
) -> None:
    """Exit 1 while any hard collision is unresolved."""
    root = _repo(repo)
    data = _require_ledger(root)
    collisions = data.get("collisions", [])
    blocking = collide.blockers(collisions)
    soft = collide.warnings(collisions)

    if not quiet:
        for collision in blocking:
            typer.echo(
                f"BLOCKING {collision['severity']:<4}  {collision['kind']:<13}  {collision['key']}"
            )
            typer.echo(f"  branches: {', '.join(collision['claims'])}")
            typer.echo(f"  decide:   premerge board --decide {collision['id']}=keep|merge|drop")
        for collision in soft:
            typer.echo(
                f"warning  {collision['severity']:<4}  {collision['kind']:<13}  {collision['key']}"
            )
        if blocking:
            typer.echo(
                f"{len(blocking)} blocking collision"
                f"{'s' if len(blocking) != 1 else ''}, "
                f"{len(soft)} soft warning{'s' if len(soft) != 1 else ''}"
            )
        else:
            typer.echo("premerge gate: clean")

    if blocking:
        raise typer.Exit(code=1)


@app.command()
def report(
    repo: Path = typer.Option(Path("."), "--repo", "-C", help="Repository root."),
    fmt: str = typer.Option("md", "--format", help="Report format (md)."),
) -> None:
    """Render the collision matrix as markdown."""
    root = _repo(repo)
    if fmt != "md":
        _fail(f"unknown --format {fmt!r} (expected md)")
    data = _require_ledger(root)
    typer.echo(board.render_report(data), nl=False)
