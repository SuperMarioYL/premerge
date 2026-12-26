"""Read-only git access: merge bases, per-branch diffs, and file blobs.

Every call shells out to ``git -C <repo>``. Premerge never mutates a branch,
index, or working tree; it only reads commits and blobs.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class GitError(RuntimeError):
    """A git subprocess failed in a way the caller cannot recover from."""


def git(repo: Path, *args: str) -> str:
    """Run ``git -C repo <args>`` and return stdout, raising on failure."""
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise GitError(f"git {' '.join(args)} failed: {detail}")
    return proc.stdout


def resolve_repo(path: str | Path) -> Path:
    """Return the work-tree root that contains ``path``."""
    start = Path(path).expanduser().resolve()
    try:
        top = git(start, "rev-parse", "--show-toplevel").strip()
    except GitError as exc:
        raise GitError(f"{start} is not inside a git work tree") from exc
    return Path(top)


def resolve_rev(repo: Path, rev: str) -> str:
    return git(repo, "rev-parse", "--verify", f"{rev}^{{commit}}").strip()


# A fresh clone checks out only the default branch; every other branch exists
# solely as a remote-tracking ref. Prefer the local ref, then the explicit
# remote-tracking ref, then git's ``origin/<name>`` shorthand.
_BRANCH_REF_TEMPLATES = (
    "refs/heads/{name}",
    "refs/remotes/origin/{name}",
    "origin/{name}",
)


def resolve_branch(repo: Path, name: str) -> str:
    """Resolve a branch name (or plain rev) to a commit sha.

    Explicit refs are tried before git's own revision shorthand so a name
    that exists both locally and on ``origin`` always resolves to the local
    branch, matching what the user would type in a checkout.
    """
    attempted = [template.format(name=name) for template in _BRANCH_REF_TEMPLATES]
    for ref in attempted:
        try:
            return resolve_rev(repo, ref)
        except GitError:
            continue
    try:
        return resolve_rev(repo, name)
    except GitError:
        raise GitError(
            f"cannot resolve branch {name!r}; tried {', '.join(attempted)}"
        ) from None


def merge_base(repo: Path, base: str, branch: str) -> str:
    return git(repo, "merge-base", base, branch).strip()


def list_branches(repo: Path) -> list[str]:
    """Branch names present locally or as ``origin`` remote-tracking refs."""
    out = git(
        repo,
        "for-each-ref",
        "--format=%(refname)",
        "refs/heads",
        "refs/remotes/origin",
    )
    names: set[str] = set()
    for ref in out.splitlines():
        ref = ref.strip()
        if ref.startswith("refs/heads/"):
            names.add(ref[len("refs/heads/") :])
        elif ref.startswith("refs/remotes/origin/"):
            name = ref[len("refs/remotes/origin/") :]
            if name != "HEAD":
                names.add(name)
    return sorted(names)


def file_at(repo: Path, rev: str, path: str) -> str | None:
    """Return the blob for ``path`` at ``rev`` or ``None`` when absent."""
    proc = subprocess.run(
        ["git", "-C", str(repo), "show", f"{rev}:{path}"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        return None
    return proc.stdout


def config_value(repo: Path, key: str, default: str = "") -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), "config", "--get", key],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.stdout.strip() or default


def commit_iso(repo: Path, rev: str) -> str:
    """Committer timestamp of ``rev`` as ISO-8601 in UTC.

    Used as the ledger's ``at`` value so the ledger stays free of
    wall-clock time while still recording when the chosen change landed.
    """
    raw = git(repo, "show", "-s", "--format=%cI", rev).strip()
    return datetime.fromisoformat(raw).astimezone(timezone.utc).isoformat()


@dataclass(frozen=True)
class Hunk:
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    header: str

    @property
    def new_range(self) -> tuple[int, int]:
        return (self.new_start, self.new_start + max(self.new_count, 1) - 1)


@dataclass
class FileChange:
    path: str
    status: str  # "A" added, "M" modified, "R" renamed, "D" deleted
    hunks: list[Hunk] = field(default_factory=list)

    def touch(self, start: int, end: int) -> Hunk | None:
        """First hunk whose new-side range overlaps ``[start, end]``."""
        for hunk in self.hunks:
            low, high = hunk.new_range
            if low <= end and start <= high:
                return hunk
        return None


def _strip_diff_path(raw: str) -> str:
    value = raw.strip()
    if value.startswith('"') and value.endswith('"'):
        value = value[1:-1]
    if value == "/dev/null":
        return ""
    if value.startswith("b/") or value.startswith("a/"):
        return value[2:]
    return value


def changed_files(repo: Path, base: str, branch: str) -> list[FileChange]:
    """Parse ``git diff --unified=0`` between two revisions."""
    out = git(
        repo,
        "-c",
        "core.quotepath=false",
        "diff",
        "--no-color",
        "--no-ext-diff",
        "--find-renames",
        "--unified=0",
        base,
        branch,
    )

    changes: list[FileChange] = []
    current: FileChange | None = None
    for line in out.splitlines():
        if line.startswith("diff --git "):
            current = FileChange(path="", status="M")
            changes.append(current)
            continue
        if current is None:
            continue
        if line.startswith("new file mode"):
            current.status = "A"
            continue
        if line.startswith("deleted file mode"):
            current.status = "D"
            continue
        if line.startswith("rename from "):
            current.status = "R"
            continue
        if line.startswith("+++ "):
            path = _strip_diff_path(line[4:])
            if path:
                current.path = path
            continue
        if line.startswith("--- ") or line.startswith("index "):
            continue
        match = _HUNK_RE.match(line)
        if match:
            current.hunks.append(
                Hunk(
                    old_start=int(match.group(1)),
                    old_count=int(match.group(2) or 1),
                    new_start=int(match.group(3)),
                    new_count=int(match.group(4) or 1),
                    header=line.strip(),
                )
            )

    return [change for change in changes if change.path]
