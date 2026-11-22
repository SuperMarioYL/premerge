# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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

[Unreleased]: https://github.com/SuperMarioYL/premerge/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/SuperMarioYL/premerge/releases/tag/v0.1.0
