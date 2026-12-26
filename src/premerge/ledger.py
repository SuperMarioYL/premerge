"""The committed ledger: ``.premerge/ledger.yaml`` and its config.

The ledger is the only state Premerge owns. It is written deterministically
(no timestamps, stable field and row order) so two scans of the same commits
produce byte-identical files.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any, Iterable

import yaml

from .claims import CLAIM_KINDS, Claim

SCHEMA_VERSION = 1
STATE_DIR = ".premerge"
LEDGER_NAME = "ledger.yaml"
CONFIG_NAME = "config.yaml"

STATUS_OPEN = "UNRESOLVED"
STATUS_DECIDED = "DECIDED"
DECISION_CHOICES = ("keep", "merge", "drop")

DEFAULT_CONFIG: dict[str, Any] = {
    "schema": SCHEMA_VERSION,
    "base": "main",
    "kinds": {kind: True for kind in CLAIM_KINDS},
}


class StateFileError(RuntimeError):
    """A state file exists but cannot be read or parsed."""


class _Dumper(yaml.SafeDumper):
    def increase_indent(self, flow: bool = False, indentless: bool = False):
        return super().increase_indent(flow, False)


def dump_yaml(data: Any) -> str:
    return yaml.dump(
        data,
        Dumper=_Dumper,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
        width=4096,
    )


def load_yaml(text: str) -> Any:
    return yaml.safe_load(text)


def state_dir(repo: Path) -> Path:
    return repo / STATE_DIR


def ledger_path(repo: Path) -> Path:
    return state_dir(repo) / LEDGER_NAME


def config_path(repo: Path) -> Path:
    return state_dir(repo) / CONFIG_NAME


def _load_mapping(path: Path) -> dict[str, Any]:
    try:
        parsed = load_yaml(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        detail = " ".join(str(exc).split())
        raise StateFileError(
            f"cannot read {path}: invalid YAML: {detail}"
        ) from exc
    except (OSError, UnicodeError) as exc:
        raise StateFileError(f"cannot read {path}: {exc}") from exc
    if not isinstance(parsed, dict):
        raise StateFileError(
            f"cannot read {path}: invalid YAML: expected a mapping"
        )
    return parsed


def _atomic_write(path: Path, text: str) -> None:
    """Write ``text`` via a fsynced sibling temp file and an atomic rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
        delete=False,
    )
    temp_path = Path(handle.name)
    try:
        with handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    except BaseException:
        try:
            temp_path.unlink()
        except OSError:
            pass
        raise


def init_config(repo: Path, base: str) -> tuple[Path, bool]:
    path = config_path(repo)
    if path.exists():
        load_config(repo)
        return path, False
    config = {
        "schema": SCHEMA_VERSION,
        "base": base,
        "kinds": dict(DEFAULT_CONFIG["kinds"]),
    }
    _atomic_write(path, dump_yaml(config))
    return path, True


def load_config(repo: Path) -> dict[str, Any]:
    path = config_path(repo)
    config: dict[str, Any] = {
        "base": DEFAULT_CONFIG["base"],
        "kinds": dict(DEFAULT_CONFIG["kinds"]),
        "scope": None,
    }
    if not path.exists():
        return config
    parsed = _load_mapping(path)
    if isinstance(parsed.get("base"), str) and parsed["base"]:
        config["base"] = parsed["base"]
    kinds = parsed.get("kinds")
    if isinstance(kinds, dict):
        for kind in CLAIM_KINDS:
            if kind in kinds:
                config["kinds"][kind] = bool(kinds[kind])
    scope = parsed.get("branches", parsed.get("scope"))
    if isinstance(scope, list) and all(isinstance(item, str) for item in scope):
        config["scope"] = list(scope)
    return config


def load_ledger(repo: Path) -> dict[str, Any] | None:
    path = ledger_path(repo)
    if not path.exists():
        return None
    data = _load_mapping(path)
    expected = {
        "scan": dict,
        "claims": list,
        "collisions": list,
        "decisions": list,
    }
    for key, kind in expected.items():
        if not isinstance(data.get(key), kind):
            raise StateFileError(
                f"cannot read {path}: invalid YAML: ledger field {key!r} is missing or malformed"
            )
    return data


def save_ledger(repo: Path, ledger: dict[str, Any]) -> Path:
    path = ledger_path(repo)
    _atomic_write(path, dump_yaml(ledger))
    return path


def _normalize_decisions(decisions: Iterable[Any]) -> list[dict[str, str]]:
    normalized: dict[str, dict[str, str]] = {}
    for raw in decisions:
        if not isinstance(raw, dict):
            continue
        collision_id = str(raw.get("collision_id", "")).strip()
        if not collision_id:
            continue
        normalized[collision_id] = {
            "collision_id": collision_id,
            "choose": str(raw.get("choose", "")),
            "winner": str(raw.get("winner", "")),
            "note": str(raw.get("note", "")),
            "by": str(raw.get("by", "")),
            "at": str(raw.get("at", "")),
            "fingerprint": str(raw.get("fingerprint", "")),
        }
    return [normalized[key] for key in sorted(normalized)]


def build_ledger(
    base: str,
    branches: list[str],
    claims: Iterable[Claim],
    collisions: list[dict[str, Any]],
    decisions: Iterable[Any] = (),
    *,
    base_sha: str = "",
    refs: dict[str, dict[str, str]] | None = None,
) -> dict[str, Any]:
    prior = {
        row["collision_id"]: row for row in _normalize_decisions(decisions)
    }
    kept: dict[str, dict[str, str]] = {}
    for collision in collisions:
        decision = prior.get(collision["id"])
        if (
            decision is not None
            and decision["fingerprint"]
            and decision["fingerprint"] == collision.get("fingerprint", "")
        ):
            kept[collision["id"]] = decision
            collision["status"] = STATUS_DECIDED
        else:
            collision["status"] = STATUS_OPEN
            if decision is not None:
                collision["reconfirm"] = True

    ordered_claims = sorted(
        claims,
        key=lambda c: (c.kind, c.key, c.branch, c.path, c.line),
    )
    ordered_refs = {
        name: {
            "tip": str((refs or {}).get(name, {}).get("tip", "")),
            "merge_base": str((refs or {}).get(name, {}).get("merge_base", "")),
        }
        for name in sorted(branches)
    }
    return {
        "schema": SCHEMA_VERSION,
        "scan": {
            "base": base,
            "base_sha": base_sha,
            "branches": sorted(branches),
            "refs": ordered_refs,
        },
        "claims": [claim.to_dict() for claim in ordered_claims],
        "collisions": collisions,
        "decisions": [kept[key] for key in sorted(kept)],
    }


def upsert_decision(
    ledger: dict[str, Any],
    collision_id: str,
    choose: str,
    winner: str,
    note: str,
    by: str,
    at: str,
    fingerprint: str = "",
) -> None:
    if choose not in DECISION_CHOICES:
        raise ValueError(f"unknown decision {choose!r}")
    rows = _normalize_decisions(ledger.get("decisions", []))
    rows = [row for row in rows if row["collision_id"] != collision_id]
    rows.append(
        {
            "collision_id": collision_id,
            "choose": choose,
            "winner": winner,
            "note": note,
            "by": by,
            "at": at,
            "fingerprint": fingerprint,
        }
    )
    ledger["decisions"] = sorted(rows, key=lambda row: row["collision_id"])
    for collision in ledger.get("collisions", []):
        if collision["id"] == collision_id:
            collision["status"] = STATUS_DECIDED
            collision.pop("reconfirm", None)


def decision_for(
    ledger: dict[str, Any], collision_id: str
) -> dict[str, str] | None:
    for row in ledger.get("decisions", []):
        if row.get("collision_id") == collision_id:
            return row
    return None
