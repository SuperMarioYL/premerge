"""Turn one branch's diff into normalized intent claims.

A claim answers "what did this branch intend to change" in a form two
branches can be compared on: a test definition, a symbol name, an Alembic
revision, or a dependency spec. Keys are pure normalized strings so the
comparison never needs a model.
"""

from __future__ import annotations

import ast
import json
import re
import tomllib
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Iterable

from . import diff

CLAIM_KINDS = ("test_fix", "symbol_add", "migration_add", "dep_bump")


class ClaimExtractionError(RuntimeError):
    """A changed file could not be parsed, so its claims are unknown.

    Swallowing a parse failure would make a broken file look empty and hide
    any collision it participates in, so callers fail loudly instead.
    """

    def __init__(
        self,
        path: str,
        kind: str,
        error_type: str,
        detail: str = "",
    ) -> None:
        self.path = path
        self.kind = kind
        self.error_type = error_type
        message = f"cannot parse {path} ({kind}): {error_type}"
        if detail:
            message += f": {detail}"
        super().__init__(message)


_LANG_BY_SUFFIX = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".go": "go",
}
_SOURCE_SUFFIXES = frozenset(_LANG_BY_SUFFIX)
_MANIFEST_NAMES = frozenset({"pyproject.toml", "package.json", "go.mod"})


@dataclass(frozen=True)
class ClaimConfig:
    """Which claim kinds this scan should extract."""

    kinds: frozenset[str] = frozenset(CLAIM_KINDS)

    def enabled(self, kind: str) -> bool:
        return kind in self.kinds


@dataclass(frozen=True)
class Claim:
    agent: str
    branch: str
    base: str
    kind: str
    key: str
    path: str
    line: int
    hunk: str
    sig: str

    def to_dict(self) -> dict:
        # Field order is the ledger's on-disk schema; keep it stable.
        return {
            "agent": self.agent,
            "branch": self.branch,
            "base": self.base,
            "kind": self.kind,
            "key": self.key,
            "path": self.path,
            "line": self.line,
            "hunk": self.hunk,
            "sig": self.sig,
        }


def normalize_symbol(name: str) -> str:
    """Lowercase and collapse everything that is not word-ish into ``_``."""
    return re.sub(r"[^a-z0-9_]+", "_", name.strip().lower()).strip("_")


def extract_claims(
    repo,
    base: str,
    branch: str,
    config: ClaimConfig | None = None,
) -> list[Claim]:
    """All claims for ``branch`` relative to its merge base with ``base``."""
    config = config or ClaimConfig()
    base_rev = diff.resolve_branch(repo, base)
    branch_rev = diff.resolve_branch(repo, branch)
    merge_base = diff.merge_base(repo, base_rev, branch_rev)
    claims: list[Claim] = []
    for change in diff.changed_files(repo, merge_base, branch_rev):
        claims.extend(
            _claims_for_change(
                repo, base, branch, merge_base, change, config, branch_rev
            )
        )

    unique: dict[tuple, Claim] = {}
    for claim in claims:
        unique[(claim.kind, claim.key, claim.path, claim.line, claim.branch)] = claim
    return sorted(
        unique.values(),
        key=lambda c: (c.kind, c.key, c.path, c.line, c.branch),
    )


def _claims_for_change(
    repo,
    base: str,
    branch: str,
    merge_base: str,
    change: diff.FileChange,
    config: ClaimConfig,
    branch_rev: str,
) -> list[Claim]:
    if change.status == "D":
        return []

    path = change.path
    suffix = PurePosixPath(path).suffix.lower()
    is_test = _is_test_file(path)
    is_migration = _is_migration(path)
    new_src = diff.file_at(repo, branch_rev, path)
    if new_src is None:
        new_src = ""
    old_src = diff.file_at(repo, merge_base, path)
    old_text = old_src or ""

    claims: list[Claim] = []

    if config.enabled("test_fix") and is_test:
        claims.extend(
            _test_claims(base, branch, change, new_src, old_text)
        )

    if (
        config.enabled("symbol_add")
        and suffix in _SOURCE_SUFFIXES
        and not is_test
        and not is_migration
    ):
        claims.extend(
            _symbol_claims(base, branch, change, new_src, old_text, suffix)
        )

    if (
        config.enabled("migration_add")
        and change.status == "A"
        and is_migration
        and suffix in {".py", ".sql"}
    ):
        claims.extend(_migration_claims(base, branch, change, new_src, suffix))

    if config.enabled("dep_bump") and _is_manifest(path):
        claims.extend(_dep_claims(base, branch, change, old_src, new_src))

    return claims


# --------------------------------------------------------------------------
# paths


def _is_test_file(path: str) -> bool:
    pure = PurePosixPath(path)
    if pure.suffix != ".py":
        return False
    if pure.name.startswith("test_") or pure.name.endswith("_test.py"):
        return True
    return "tests" in pure.parts or "test" in pure.parts


def _is_migration(path: str) -> bool:
    parts = PurePosixPath(path).parts
    return "migrations" in parts or "alembic" in parts


def _is_manifest(path: str) -> bool:
    name = PurePosixPath(path).name
    if name in _MANIFEST_NAMES:
        return True
    return name.startswith("requirements") and name.endswith(".txt")


# --------------------------------------------------------------------------
# test definitions


def _parse_python(src: str, path: str, kind: str) -> ast.Module:
    try:
        return ast.parse(src)
    except (SyntaxError, ValueError) as exc:
        detail = str(exc)
        raise ClaimExtractionError(
            path, kind, type(exc).__name__, detail
        ) from exc


def _test_definitions(tree: ast.Module) -> list[tuple[tuple[str, ...], ast.AST]]:
    """Class-qualified test functions.

    The qualifier chain is rebuilt from the AST rather than from the file
    path, so two methods that share a name but live under different classes
    stay distinct. Parametrize suffixes never appear here: they are a
    collection-time artifact and two edits to one definition must meet.
    """
    found: list[tuple[tuple[str, ...], ast.AST]] = []

    def visit(body: Iterable[ast.stmt], prefix: tuple[str, ...]) -> None:
        for node in body:
            if isinstance(node, ast.ClassDef):
                visit(node.body, prefix + (node.name,))
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name.startswith("test"):
                    found.append((prefix + (node.name,), node))

    visit(tree.body, ())
    return found


def _definition_span(node: ast.AST) -> tuple[int, int]:
    start = node.lineno
    for decorator in getattr(node, "decorator_list", ()):
        start = min(start, decorator.lineno)
    return start, node.end_lineno or node.lineno


def _new_side_touch(change: diff.FileChange, start: int, end: int) -> diff.Hunk | None:
    """First hunk with new-side lines overlapping ``[start, end]``.

    Deletion-only hunks have ``new_count == 0``; their collapsed
    ``new_range`` is a fabricated point that must not attribute a test.
    """
    for hunk in change.hunks:
        if hunk.new_count <= 0:
            continue
        low = hunk.new_start
        high = hunk.new_start + hunk.new_count - 1
        if low <= end and start <= high:
            return hunk
    return None


def _old_deletion_touch(
    change: diff.FileChange, start: int, end: int
) -> diff.Hunk | None:
    """First deletion-only hunk whose old-side lines overlap ``[start, end]``."""
    for hunk in change.hunks:
        if hunk.new_count != 0:
            continue
        low = hunk.old_start
        high = hunk.old_start + max(hunk.old_count, 1) - 1
        if low <= end and start <= high:
            return hunk
    return None


def _test_claims(
    base: str,
    branch: str,
    change: diff.FileChange,
    new_src: str,
    old_src: str = "",
) -> list[Claim]:
    new_tree = _parse_python(new_src, change.path, "test_fix")
    old_tree = (
        _parse_python(old_src, change.path, "test_fix") if old_src else None
    )

    claims: list[Claim] = []

    def add(
        qualname: tuple[str, ...],
        node: ast.AST,
        hunk: diff.Hunk,
        lines: list[str],
    ) -> None:
        key = "test::" + change.path + "::" + "::".join(qualname)
        sig = lines[node.lineno - 1].strip() if node.lineno <= len(lines) else ""
        claims.append(
            Claim(
                agent=branch,
                branch=branch,
                base=base,
                kind="test_fix",
                key=key,
                path=change.path,
                line=node.lineno,
                hunk=hunk.header,
                sig=sig[:160],
            )
        )

    new_lines = new_src.splitlines()
    for qualname, node in _test_definitions(new_tree):
        hunk = _new_side_touch(change, *_definition_span(node))
        if hunk is None:
            continue
        add(qualname, node, hunk, new_lines)

    if old_tree is not None:
        old_lines = old_src.splitlines()
        for qualname, node in _test_definitions(old_tree):
            hunk = _old_deletion_touch(change, *_definition_span(node))
            if hunk is None:
                continue
            add(qualname, node, hunk, old_lines)

    return claims


# --------------------------------------------------------------------------
# symbols


_JS_PATTERNS = (
    re.compile(
        r"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)"
    ),
    re.compile(
        r"^\s*(?:export\s+(?:default\s+)?)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)"
    ),
    re.compile(
        r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*"
        r"(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>"
    ),
)
_GO_PATTERNS = (
    re.compile(r"^func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)\s*\("),
    re.compile(r"^type\s+([A-Za-z_]\w*)\b"),
)


def _symbols(src: str, suffix: str, path: str) -> dict[str, tuple[int, str]]:
    """Map normalized symbol name -> (line, original name)."""
    if suffix == ".py":
        return _python_symbols(src, path)
    if suffix in {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"}:
        return _pattern_symbols(src, _JS_PATTERNS)
    if suffix == ".go":
        return _pattern_symbols(src, _GO_PATTERNS)
    return {}


def _python_symbols(src: str, path: str) -> dict[str, tuple[int, str]]:
    tree = _parse_python(src, path, "symbol_add")

    found: dict[str, tuple[int, str]] = {}

    def add(name: str, line: int) -> None:
        norm = normalize_symbol(name)
        if norm and norm not in found:
            found[norm] = (line, name)

    def visit(body: Iterable[ast.stmt]) -> None:
        for node in body:
            if isinstance(node, ast.ClassDef):
                add(node.name, node.lineno)
                visit(node.body)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                add(node.name, node.lineno)

    visit(tree.body)
    return found


def _pattern_symbols(
    src: str, patterns: tuple[re.Pattern[str], ...]
) -> dict[str, tuple[int, str]]:
    found: dict[str, tuple[int, str]] = {}
    for lineno, line in enumerate(src.splitlines(), 1):
        for pattern in patterns:
            match = pattern.match(line)
            if not match:
                continue
            name = match.group(1)
            norm = normalize_symbol(name)
            if norm and norm not in found:
                found[norm] = (lineno, name)
            break
    return found


def _symbol_claims(
    base: str,
    branch: str,
    change: diff.FileChange,
    new_src: str,
    old_src: str,
    suffix: str,
) -> list[Claim]:
    new_symbols = _symbols(new_src, suffix, change.path)
    old_symbols = _symbols(old_src, suffix, change.path)
    lang = _LANG_BY_SUFFIX[suffix]
    fallback_hunk = change.hunks[0].header if change.hunks else ""

    claims: list[Claim] = []
    for norm in sorted(set(new_symbols) - set(old_symbols)):
        line, original = new_symbols[norm]
        hunk = change.touch(line, line)
        claims.append(
            Claim(
                agent=branch,
                branch=branch,
                base=base,
                kind="symbol_add",
                key=f"symbol::{lang}::{norm}",
                path=change.path,
                line=line,
                hunk=hunk.header if hunk else fallback_hunk,
                sig=original,
            )
        )
    return claims


# --------------------------------------------------------------------------
# alembic migrations


_MIGRATION_FIELDS = ("revision", "down_revision", "branch_labels", "depends_on")


def _migration_value(node: ast.AST) -> str | None:
    """Render one migration global as a single signature token."""
    try:
        value = ast.literal_eval(node)
    except (ValueError, SyntaxError):
        return None
    if isinstance(value, (list, tuple)):
        return ",".join(str(item) for item in value)
    if value is None:
        return None
    return str(value)


def _migration_assignments(tree: ast.Module) -> Iterable[tuple[str, ast.AST]]:
    """Yield ``(field, value_node)`` for module-level migration globals.

    Alembic's stock template annotates every global
    (``revision: str = "abc"``), so both plain and annotated assignments
    count. Only a single bare ``Name`` target can be a migration field; a
    function or class body never contributes one.
    """
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets = [node.target]
        else:
            continue
        if len(targets) != 1:
            continue
        target = targets[0]
        if isinstance(target, ast.Name) and target.id in _MIGRATION_FIELDS:
            yield target.id, node.value


def _migration_info(src: str, path: str) -> dict[str, str | None]:
    tree = _parse_python(src, path, "migration_add")
    return {
        field: _migration_value(value)
        for field, value in _migration_assignments(tree)
    }


def _migration_claims(
    base: str,
    branch: str,
    change: diff.FileChange,
    new_src: str,
    suffix: str,
) -> list[Claim]:
    directory = str(PurePosixPath(change.path).parent)
    if suffix == ".sql":
        # Raw SQL carries no revision variable; the stem is all there is.
        revision = PurePosixPath(change.path).stem
        sig = f"revision={revision} (filename stem)"
    else:
        info = _migration_info(new_src, change.path)
        revision = info.get("revision") or PurePosixPath(change.path).stem
        parts = [f"revision={revision}"]
        if "down_revision" in info:
            # Render the parent even when it is None: two new roots in one
            # directory both hang a head off "no parent", which forks Alembic
            # exactly like two children of one revision. A file that never
            # declares the field stays out of the parent comparison.
            down = info["down_revision"]
            parts.append(f"down_revision={down if down is not None else 'None'}")
        for extra in ("branch_labels", "depends_on"):
            if info.get(extra):
                parts.append(f"{extra}={info[extra]}")
        sig = " ".join(parts)

    hunk = change.hunks[0].header if change.hunks else ""
    return [
        Claim(
            agent=branch,
            branch=branch,
            base=base,
            kind="migration_add",
            key=f"migration::{directory}::{revision}",
            path=change.path,
            line=1,
            hunk=hunk,
            sig=sig,
        )
    ]


# --------------------------------------------------------------------------
# dependency manifests


_REQUIREMENT_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*(.*)$")


def _add_requirement(specs: dict[str, str], raw: str) -> None:
    raw = raw.strip()
    if not raw or raw.startswith(("#", "-")):
        return
    match = _REQUIREMENT_RE.match(raw)
    if not match:
        return
    package = match.group(1).lower()
    specs[package] = match.group(2).strip()


def _parse_pyproject(text: str, path: str) -> dict[str, str]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ClaimExtractionError(
            path, "dep_bump", type(exc).__name__, str(exc)
        ) from exc

    def require_table(value: object, label: str) -> dict:
        if value is None:
            return {}
        if not isinstance(value, dict):
            raise ClaimExtractionError(
                path,
                "dep_bump",
                "TOMLStructureError",
                f"{label} must be a table, got {type(value).__name__}",
            )
        return value

    def require_string_list(value: object, label: str) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list) or not all(
            isinstance(item, str) for item in value
        ):
            raise ClaimExtractionError(
                path,
                "dep_bump",
                "TOMLStructureError",
                f"{label} must be a list of strings, got {type(value).__name__}",
            )
        return value

    specs: dict[str, str] = {}
    project = require_table(data.get("project"), "project")
    for raw in require_string_list(
        project.get("dependencies"), "project.dependencies"
    ):
        _add_requirement(specs, raw)
    for group_name, group in require_table(
        project.get("optional-dependencies"), "project.optional-dependencies"
    ).items():
        for raw in require_string_list(
            group, f"project.optional-dependencies.{group_name}"
        ):
            _add_requirement(specs, raw)

    tool = require_table(data.get("tool"), "tool")
    poetry = require_table(tool.get("poetry"), "tool.poetry")
    for raw_name, value in require_table(
        poetry.get("dependencies"), "tool.poetry.dependencies"
    ).items():
        package = raw_name.split("[")[0].strip().lower()
        if package == "python":
            continue
        if isinstance(value, dict):
            specs[package] = str(value.get("version", ""))
        else:
            specs[package] = str(value)
    return specs


def _parse_package_json(text: str, path: str) -> dict[str, str]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ClaimExtractionError(
            path, "dep_bump", type(exc).__name__, str(exc)
        ) from exc
    if not isinstance(data, dict):
        raise ClaimExtractionError(
            path,
            "dep_bump",
            "JSONStructureError",
            f"top-level value must be an object, got {type(data).__name__}",
        )
    specs: dict[str, str] = {}
    for field in (
        "dependencies",
        "devDependencies",
        "optionalDependencies",
        "peerDependencies",
    ):
        block = data.get(field)
        if block is None:
            continue
        if not isinstance(block, dict):
            raise ClaimExtractionError(
                path,
                "dep_bump",
                "JSONStructureError",
                f"{field} must be an object, got {type(block).__name__}",
            )
        for package, spec in block.items():
            specs[package.lower()] = str(spec)
    return specs


# Block forms accepted by the go.mod grammar. Only require entries contribute
# dependency claims; the other blocks still have to be recognized so valid
# files are not reported as parse errors.
_GO_MOD_BLOCK_DIRECTIVES = frozenset(
    {"require", "replace", "exclude", "retract", "tool", "godebug"}
)


def _parse_go_mod(text: str, path: str) -> dict[str, str]:
    specs: dict[str, str] = {}
    block: str | None = None
    has_module = False

    def malformed(lineno: int, detail: str) -> ClaimExtractionError:
        return ClaimExtractionError(
            path,
            "dep_bump",
            "GoModParseError",
            f"line {lineno}: {detail}",
        )

    def require_entry(lineno: int, entry: str) -> None:
        fields = entry.split()
        if len(fields) != 2 or not fields[1].startswith("v"):
            raise malformed(
                lineno, f"malformed require entry {entry!r}"
            )
        specs[fields[0].lower()] = fields[1]

    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.split("//")[0].strip()
        if not stripped:
            continue
        if block is not None:
            if stripped == ")":
                block = None
                continue
            if block == "require":
                require_entry(lineno, stripped)
            elif block == "replace":
                if "=>" not in stripped:
                    raise malformed(
                        lineno, f"malformed replace entry {stripped!r}"
                    )
            elif block == "exclude":
                if len(stripped.split()) != 2:
                    raise malformed(
                        lineno, f"malformed exclude entry {stripped!r}"
                    )
            continue

        parts = stripped.split(None, 1)
        head = parts[0]
        rest = parts[1].strip() if len(parts) > 1 else ""
        if rest == "(":
            if head not in _GO_MOD_BLOCK_DIRECTIVES:
                raise malformed(
                    lineno, f"unexpected block directive {stripped!r}"
                )
            block = head
            continue
        if head == "module":
            if not rest:
                raise malformed(lineno, "module directive requires a path")
            has_module = True
        elif head in {"go", "toolchain"}:
            if not rest:
                raise malformed(
                    lineno, f"{head} directive requires a value"
                )
        elif head == "require":
            require_entry(lineno, rest)
        elif head == "replace":
            if "=>" not in rest:
                raise malformed(
                    lineno, f"malformed replace entry {rest!r}"
                )
        elif head == "exclude":
            if len(rest.split()) != 2:
                raise malformed(
                    lineno, f"malformed exclude entry {rest!r}"
                )
        elif head in {"retract", "tool", "godebug"}:
            if not rest:
                raise malformed(
                    lineno, f"{head} directive requires a value"
                )
        else:
            raise malformed(lineno, f"unrecognized directive {stripped!r}")

    if block is not None:
        raise ClaimExtractionError(
            path,
            "dep_bump",
            "GoModParseError",
            f"unterminated {block} block",
        )
    if not has_module:
        raise ClaimExtractionError(
            path,
            "dep_bump",
            "GoModParseError",
            "missing module directive",
        )
    return specs


def _parse_requirements(text: str) -> dict[str, str]:
    specs: dict[str, str] = {}
    for line in text.splitlines():
        stripped = re.split(r"\s#", line.strip())[0].strip()
        _add_requirement(specs, stripped)
    return specs


def _parse_manifest(path: str, text: str) -> dict[str, tuple[str, int]]:
    name = PurePosixPath(path).name
    if name == "pyproject.toml":
        specs = _parse_pyproject(text, path)
    elif name == "package.json":
        specs = _parse_package_json(text, path)
    elif name == "go.mod":
        specs = _parse_go_mod(text, path)
    elif name.startswith("requirements") and name.endswith(".txt"):
        specs = _parse_requirements(text)
    else:
        return {}
    return {package: (spec, _locate_line(text, package)) for package, spec in specs.items()}


def _locate_line(text: str, token: str) -> int:
    pattern = re.compile(
        rf"(?<![\w.-]){re.escape(token)}(?![\w-])", re.IGNORECASE
    )
    for lineno, line in enumerate(text.splitlines(), 1):
        if pattern.search(line):
            return lineno
    return 1


def _dep_claims(
    base: str,
    branch: str,
    change: diff.FileChange,
    old_src: str | None,
    new_src: str,
) -> list[Claim]:
    # A newly added manifest has no old blob at the merge base; that absence
    # is not a parse failure. Any present blob must parse.
    old_deps = (
        _parse_manifest(change.path, old_src) if old_src is not None else {}
    )
    new_deps = _parse_manifest(change.path, new_src)
    fallback_hunk = change.hunks[0].header if change.hunks else ""

    claims: list[Claim] = []
    for package in sorted(new_deps):
        spec, line = new_deps[package]
        if package not in old_deps:
            sig = f"added {spec}"
        elif old_deps[package][0] != spec:
            sig = f"{old_deps[package][0]} -> {spec}"
        else:
            continue
        hunk = change.touch(line, line)
        claims.append(
            Claim(
                agent=branch,
                branch=branch,
                base=base,
                kind="dep_bump",
                key=f"dep::{change.path}::{package}",
                path=change.path,
                line=line,
                hunk=hunk.header if hunk else fallback_hunk,
                sig=sig,
            )
        )
    return claims
