"""The committed ledger: ``.premerge/ledger.yaml`` and its config.

The ledger is the only state Premerge owns. It is written deterministically
(no timestamps, stable field and row order) so two scans of the same commits
produce byte-identical files.
"""

from __future__ import annotations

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


def init_config(repo: Path, base: str) -> tuple[Path, bool]:
    path = config_path(repo)
    if path.exists():
        return path, False
    path.parent.mkdir(parents=True, exist_ok=True)
    config = {
        "schema": SCHEMA_VERSION,
        "base": base,
        "kinds": dict(DEFAULT_CONFIG["kinds"]),
    }
    path.write_text(dump_yaml(config), encoding="utf-8")
    return path, True


def load_config(repo: Path) -> dict[str, Any]:
    path = config_path(repo)
    config = {
        "base": DEFAULT_CONFIG["base"],
        "kinds": dict(DEFAULT_CONFIG["kinds"]),
    }
    if not path.exists():
        return config
    parsed = load_yaml(path.read_text(encoding="utf-8")) or {}
    if isinstance(parsed, dict):
        if isinstance(parsed.get("base"), str) and parsed["base"]:
            config["base"] = parsed["base"]
        kinds = parsed.get("kinds")
        if isinstance(kinds, dict):
            for kind in CLAIM_KINDS:
                if kind in kinds:
                    config["kinds"][kind] = bool(kinds[kind])
    return config


def load_ledger(repo: Path) -> dict[str, Any] | None:
    path = ledger_path(repo)
    if not path.exists():
        return None
    parsed = load_yaml(path.read_text(encoding="utf-8"))
    return parsed if isinstance(parsed, dict) else None


def save_ledger(repo: Path, ledger: dict[str, Any]) -> Path:
    path = ledger_path(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_yaml(ledger), encoding="utf-8")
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
        }
    return [normalized[key] for key in sorted(normalized)]


def build_ledger(
    base: str,
    branches: list[str],
    claims: Iterable[Claim],
    collisions: list[dict[str, Any]],
    decisions: Iterable[Any] = (),
) -> dict[str, Any]:
    rows = _normalize_decisions(decisions)
    decided = {row["collision_id"] for row in rows}
    for collision in collisions:
        collision["status"] = (
            STATUS_DECIDED if collision["id"] in decided else STATUS_OPEN
        )

    ordered_claims = sorted(
        claims,
        key=lambda c: (c.kind, c.key, c.branch, c.path, c.line),
    )
    return {
        "schema": SCHEMA_VERSION,
        "scan": {"base": base, "branches": sorted(branches)},
        "claims": [claim.to_dict() for claim in ordered_claims],
        "collisions": collisions,
        "decisions": rows,
    }


def upsert_decision(
    ledger: dict[str, Any],
    collision_id: str,
    choose: str,
    winner: str,
    note: str,
    by: str,
    at: str,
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
        }
    )
    ledger["decisions"] = sorted(rows, key=lambda row: row["collision_id"])
    for collision in ledger.get("collisions", []):
        if collision["id"] == collision_id:
            collision["status"] = STATUS_DECIDED


def decision_for(
    ledger: dict[str, Any], collision_id: str
) -> dict[str, str] | None:
    for row in ledger.get("decisions", []):
        if row.get("collision_id") == collision_id:
            return row
    return None
