# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.0] - 2026-12-27

### Fixed

- `scan` records the resolved base SHA and a per-branch `{tip, merge_base}`
  map in `.premerge/ledger.yaml`; `gate` re-resolves every recorded ref and
  fails closed with a stale-ledger instruction when a branch or base moved,
  a ref is missing, or an in-scope repository branch was not scanned.
- Decisions are bound to a fingerprint of the colliding claims; a rescan
  keeps a prior decision only when the fingerprint still matches, otherwise
  the collision returns to `UNRESOLVED` and asks for re-confirmation.
- `board --decide` resolves the winner through local and remote-tracking
  refs before reading its commit timestamp, refuses to write an empty `at`,
  validates every item before mutating the ledger, and saves once per call.
- Ledger and config writes go through a fsynced sibling temp file and an
  atomic rename; corrupt or unreadable state files fail with an actionable
  message instead of a traceback.
- Claim extraction fails loudly on unparseable changed files (Python,
  `pyproject.toml`, `package.json`, `go.mod`) instead of emitting zero claims,
  and deletion-only hunks are attributed to merge-base definition spans.
- Malformed `go.mod` files are rejected while valid `tool` / `godebug`
  blocks are accepted.
- Git blobs are decoded as UTF-8 with any leading BOM removed, so
  BOM-prefixed test files, migrations, symbols and manifests still produce
  claims instead of silently colliding with nothing.
- C-quoted git paths are unescaped before reading blobs, and `git show`
  failures on present files raise a `GitError` instead of being treated as
  absent content.

### Added

- Regression tests covering stale ledgers, unscanned branches, branch
  rewrites, remote-only winners, batch atomicity, corrupt state, failed
  saves, deletion hunks and parse failures.

## [0.1.0] - 2026-11-23

### Added

- m1 — `premerge claims --branch <rev>` extracts a deterministic claim list
  (`test_fix`, `symbol_add`, `migration_add`, `dep_bump`) for one branch, with
  class-qualified pytest keys, in-file Alembic revisions, and dependency specs
  from `pyproject.toml`, `package.json`, `go.mod` and `requirements*.txt`.
- m2 — `premerge scan` builds the pairwise collision board, `premerge board`
  records `keep` / `merge` / `drop` in `.premerge/ledger.yaml`, and
  `premerge gate` exits 1 until every hard collision is decided. Soft
  collisions warn without blocking.
- m3 — `premerge report --format md` renders an N-branch collision matrix for
  pull requests; six-branch demo fixture, real asciinema recording, bilingual
  README, MIT license, CI and tag-triggered release workflows.
- `premerge init`, `premerge show <id>` and `--version` reporting the installed
  distribution version.
- 40 tests covering claim extraction, collision severity, ledger round-trips
  and the CLI on a fresh clone.

[Unreleased]: https://github.com/SuperMarioYL/premerge/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/SuperMarioYL/premerge/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/SuperMarioYL/premerge/releases/tag/v0.1.0
