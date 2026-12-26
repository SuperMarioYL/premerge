**English** | [简体中文](./README.md)

<p align="center">
  <picture>
    <source media="(max-width: 600px) and (prefers-reduced-motion: reduce)" srcset="./assets/hero-mobile-static.svg">
    <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="./assets/hero-mobile-dark.svg">
    <source media="(max-width: 600px)" srcset="./assets/hero-mobile-light.svg">
    <source media="(prefers-reduced-motion: reduce)" srcset="./assets/hero-static.svg">
    <source media="(prefers-color-scheme: dark)" srcset="./assets/hero-dark.svg">
    <img src="./assets/hero-light.svg" width="1200" alt="Two agent branches collide on one test definition; premerge gate exits 1 until a keep / merge / drop decision is recorded">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/SuperMarioYL/premerge/releases"><img alt="version 0.2.0" src="https://img.shields.io/badge/version-0.2.0-2f8f78?style=flat-square"></a>
  <img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-3776ab?style=flat-square&logo=python&logoColor=white">
  <a href="./LICENSE"><img alt="MIT" src="https://img.shields.io/badge/license-MIT-2f8f78?style=flat-square"></a>
  <a href="./.github/workflows/ci.yml"><img alt="CI: pytest + fixture e2e" src="https://img.shields.io/badge/CI-pytest%20%2B%20fixture-brightgreen?style=flat-square"></a>
  <img alt="no network calls" src="https://img.shields.io/badge/network-none-lightgrey?style=flat-square">
</p>

> **Two agents changed the same test and `git merge` says clean. Premerge crashes them together before the merge and makes you record one keep / merge / drop decision.**

Premerge is a pre-merge intent-collision ledger for parallel coding agents. It reads each branch's diff against the merge base, normalizes every change into one of four comparable keys, lists duplicates and forks, and holds the merge with an exit code until you record a decision for every hard collision. Decisions live in `.premerge/ledger.yaml`, committed and reviewed with the pull request.

- Four claim kinds: `test_fix`, `symbol_add`, `migration_add`, `dep_bump`
- Every match is a normalized string comparison: no model call, no network
- One process, one repository, read-only git; the ledger is a diffable YAML file

<h2><img src="./assets/icons/bulb.svg" width="22" height="22" alt=""> The problem is duplication, not conflict</h2>

Give each agent its own brief and run them in parallel against one repository; it is the usual way to divide delivery time by N. The danger is that git compares text lines. When two agents fix the same failing test from different lines, add an Alembic revision each under the same migration directory, or write the same helper into two files, `git merge` hands you a clean result. The duplication only surfaces after the merge, as rework, doubled migrations, and the O(N²) attention cost of a reviewer comparing branches pairwise.

All of these duplicates share a shape: they land on the same `(kind, key)` while their text does not overlap. Premerge does one thing about it — it lists the identical or forked keys before the merge and leaves an auditable decision for each pair.

When parallel agents divide work in the language of "you own this skill / this test / this migration", two briefs pointing at one existing definition are not unusual. Once a repository's parallel writer count goes from one or two to N, duplication stops being anecdotal and becomes structural. That is the scale at which this layer earns its place.

<h2><img src="./assets/icons/download.svg" width="22" height="22" alt=""> Install</h2>

v0.2.0 installs from source and needs Python 3.12+. The clone URL below is the published repository:

```bash
git clone https://github.com/SuperMarioYL/premerge
cd premerge
python -m venv .venv
. .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install .
premerge --version            # 0.2.0
```

The runtime dependencies are `typer`, `PyYAML` and `rich`. No service, database or API key. For development use `pip install -e '.[dev]'` and run the suite with `pytest -q`.

<h2><img src="./assets/icons/bolt.svg" width="22" height="22" alt=""> Quickstart</h2>

The repository ships a deterministic fixture: `demo/fixture/make_fixture.sh` creates six branches. `agent-auth` and `agent-refresh` fix the same `test_token_refresh` from different lines, and `agent-migrate-a` / `agent-migrate-b` each hang a new Alembic revision off the same `down_revision`. Run these from the repository root (continuing the install section); every command can be pasted as-is:

```bash
# 1. build the fixture and enter it
bash demo/fixture/make_fixture.sh /tmp/premerge-demo/repo
cd /tmp/premerge-demo/repo

# 2. write .premerge/config.yaml
premerge init

# 3. scan all six agent branches in the repository
premerge scan --base main \
  --branch agent-auth --branch agent-refresh \
  --branch agent-migrate-a --branch agent-migrate-b \
  --branch agent-deps-a --branch agent-deps-b
```

```
COLLISION hard  migration_add  migration::migrations/versions::down_revision=base00000000
  agent-migrate-a migrations/versions/2024_07_24_1113-1dd9fa5b38ff_add_token_scope.py:1  @@ -0,0 +1,18 @@
  agent-migrate-b migrations/versions/0335b1eb9c40_add_batch_item_id_to_messages.py:1  @@ -0,0 +1,21 @@
  decision: UNRESOLVED
COLLISION hard  test_fix       test::tests/test_auth.py::test_token_refresh
  agent-auth     tests/test_auth.py:4  @@ -9 +9 @@ def test_token_refresh():
  agent-refresh  tests/test_auth.py:4  @@ -18 +18 @@ def test_token_refresh():
  decision: UNRESOLVED
COLLISION soft  dep_bump       dep::pyproject.toml::httpx
  agent-deps-a   pyproject.toml:6  @@ -6 +6 @@ dependencies = [
  agent-deps-b   pyproject.toml:6  @@ -6 +6 @@ dependencies = [
  decision: UNRESOLVED
COLLISION soft  symbol_add     symbol::python::bump_guard
  agent-deps-a   src/app/deps_a.py:4  @@ -0,0 +1,5 @@
  agent-deps-b   src/app/deps_b.py:4  @@ -0,0 +1,6 @@
  decision: UNRESOLVED
4 collisions, 0 decided, 2 blocking
ledger: .premerge/ledger.yaml
```

`gate` exits 1 while the hard collisions are undecided; soft collisions warn without blocking:

```bash
premerge gate; echo "exit=$?"
```

```
BLOCKING hard  migration_add  migration::migrations/versions::down_revision=base00000000
  branches: agent-migrate-a, agent-migrate-b
  decide:   premerge board --decide c72f37262=keep|merge|drop
BLOCKING hard  test_fix       test::tests/test_auth.py::test_token_refresh
  branches: agent-auth, agent-refresh
  decide:   premerge board --decide c5efeaab2=keep|merge|drop
warning  soft  dep_bump       dep::pyproject.toml::httpx
warning  soft  symbol_add     symbol::python::bump_guard
2 blocking collisions, 2 soft warnings
exit=1
```

Record decisions for both hard collisions, the ledger moves to `DECIDED`, and the gate opens:

```bash
premerge board --decide c5efeaab2=merge --decide c72f37262=merge --note "merge both hard pairs"
premerge gate; echo "exit=$?"
```

```
warning  soft  dep_bump       dep::pyproject.toml::httpx
warning  soft  symbol_add     symbol::python::bump_guard
premerge gate: clean
exit=0
```

Finally, render the collision matrix as markdown you can paste into a pull request:

```bash
premerge report
```

The collision id is a content hash of `(kind, key, branches)`. On this fixture the two hard ids are always `c5efeaab2` and `c72f37262`; in your own repository, take them from the `gate` output above.

`gate` does not just trust the stored ledger status: it re-resolves the recorded `base` and every branch SHA, and fails closed with an instruction to re-run `premerge scan` when an in-scope repository branch is missing from the scan. If `.premerge/config.yaml` adds a `branches` glob list, only matching branches are checked. A commit added after the scan, a moved base or an unresolvable branch makes `gate` exit non-zero instead of printing `premerge gate: clean`. On rescan each decision is bound to a fingerprint of the colliding claims (path / line / hunk / sig); when a branch rewrite changes that fingerprint the old decision is not carried forward, the collision returns to `UNRESOLVED`, and the output asks for re-confirmation.

<h2><img src="./assets/icons/terminal.svg" width="22" height="22" alt=""> Demo</h2>

A real 26-second terminal recording covering `init → scan (six branches) → gate(1) → board → gate(0) → report`:

```bash
asciinema play docs/demo/premerge-demo.cast
```

The recording is [`docs/demo/premerge-demo.cast`](./docs/demo/premerge-demo.cast) (asciicast v2). GitHub does not play `.cast` files; open it with `asciinema play`, or read the plain transcript with `asciinema convert -f raw docs/demo/premerge-demo.cast -` (on asciinema 3.x, `cat` takes at least two files, so it cannot be used this way). The capture environment and reproduction steps are in [`docs/demo/README.md`](./docs/demo/README.md).

<h2><img src="./assets/icons/sitemap.svg" width="22" height="22" alt=""> How it works</h2>

```
git diff (subprocess, read-only)
  └─ diff.py     hunks per branch against the merge base
     claims.py   normalize into Claim[] (Python ast / JS-TS / Go / manifests / Alembic)
     collide.py  group by (kind, key) → Collision[] + severity, plus blockers / warnings
     ledger.py   read and write .premerge/ledger.yaml, apply decisions
     board.py    terminal board and interactive keep / merge / drop
     cli.py      Typer command entry point; the gate subcommand sets the exit code from collide.blockers
```

The four claim kinds and their keys:

| kind | key | normalization |
| --- | --- | --- |
| `test_fix` | `test::<path>::<Class::test_name>` | pytest node id with the parameter suffix removed. Module-level tests omit `Class::`; same-named methods under different classes are two keys |
| `symbol_add` | `symbol::<lang>::<normalized_name>` | newly added function / class / method names, lowercased with non-word runs collapsed to `_` |
| `migration_add` | `migration::<directory>::<revision>` | the `revision` literal read from the file body, not the filename template; `down_revision` is parsed too |
| `dep_bump` | `dep::<manifest>::<package>` | `pyproject.toml`, `package.json`, `go.mod` and `requirements*.txt` |

A `test_fix` key hangs on the test definition: `tests/test_segment.py::TestSegmentSingle::test_rejects_empty` and `::TestSegmentLongText::test_rejects_empty` are two claims and do not collide, while several changed rows of one parametrized function are one key. The `migration_add` revision comes from the file body because real trees are inconsistent: gpustack puts a date first in the filename, dify and letta put the revision first.

What counts as a collision, and what blocks the merge:

| Situation | Severity | `gate` |
| --- | --- | --- |
| Same test definition or same migration revision | hard | blocks |
| Two different revisions under one directory with the same `down_revision` (Alembic fork) | hard | blocks |
| Same symbol name added at the same path | hard | blocks |
| Different version specs for one package in one manifest | soft | warns |
| Same symbol name added at different paths | soft | warns |
| Both branches write the same version spec for one package | — | passes (agreement, not a collision) |

The ledger is `.premerge/ledger.yaml`, schema version 1:

```yaml
schema: 1
scan:
  base: main
  base_sha: 8aa739af6053e8ae5f3113678f17b0af2479e5f6
  branches: [agent-auth, agent-refresh]
  refs:
    agent-auth:
      tip: 0b52ff1b41203b2d2617da6be3aaa9534219f019
      merge_base: 8aa739af6053e8ae5f3113678f17b0af2479e5f6
    agent-refresh:
      tip: bf960961130f75dc07a2484a1f474d7a15a972df
      merge_base: 8aa739af6053e8ae5f3113678f17b0af2479e5f6
claims:
  - agent: agent-auth
    branch: agent-auth
    base: main
    kind: test_fix
    key: test::tests/test_auth.py::test_token_refresh
    path: tests/test_auth.py
    line: 4
    hunk: '@@ -9 +9 @@ def test_token_refresh():'
    sig: 'def test_token_refresh():'
collisions:
  - id: c5efeaab2
    kind: test_fix
    key: test::tests/test_auth.py::test_token_refresh
    claims: [agent-auth, agent-refresh]
    severity: hard
    status: DECIDED
    fingerprint: bc09dc5a86043561
decisions:
  - collision_id: c5efeaab2
    choose: merge
    winner: agent-auth
    note: merge both assertions
    by: supermario_leo
    at: '2026-01-02T00:00:00+00:00'
    fingerprint: bc09dc5a86043561
```

`premerge init` writes a config that can switch each extractor on or off; an optional `branches` glob list narrows the scan scope that `gate` checks (the quickstart scans all six branches, so the key is absent):

```yaml
schema: 1
base: main
kinds:
  test_fix: true
  symbol_add: true
  migration_add: true
  dep_bump: true
```

Scanning the same commits twice produces a byte-identical `ledger.yaml`: the scan records the resolved `base_sha` and each branch's `{tip, merge_base}`, claims, collisions and decisions are sorted, and the file has no wall-clock fields. `decisions[].at` is the winner branch commit's committer timestamp in UTC, so it is fixed by the commits and does not depend on when you scan. Inspect one collision with `premerge show <id>`:

```
$ premerge show c5efeaab2
collision c5efeaab2
  kind:     test_fix
  key:      test::tests/test_auth.py::test_token_refresh
  severity: hard
  status:   DECIDED
  claims:
    agent-auth     tests/test_auth.py:4  @@ -9 +9 @@ def test_token_refresh():
    agent-refresh  tests/test_auth.py:4  @@ -18 +18 @@ def test_token_refresh():
  decision: DECIDED merge winner=agent-auth  note: merge both assertions
```

Scanning all six fixture branches yields one collision of each kind:

```
$ premerge scan --base main --branch agent-auth --branch agent-refresh --branch agent-migrate-a --branch agent-migrate-b --branch agent-deps-a --branch agent-deps-b
COLLISION hard  migration_add  migration::migrations/versions::down_revision=base00000000
  agent-migrate-a migrations/versions/2024_07_24_1113-1dd9fa5b38ff_add_token_scope.py:1  @@ -0,0 +1,18 @@
  agent-migrate-b migrations/versions/0335b1eb9c40_add_batch_item_id_to_messages.py:1  @@ -0,0 +1,21 @@
  decision: UNRESOLVED
COLLISION hard  test_fix       test::tests/test_auth.py::test_token_refresh
  agent-auth     tests/test_auth.py:4  @@ -9 +9 @@ def test_token_refresh():
  agent-refresh  tests/test_auth.py:4  @@ -18 +18 @@ def test_token_refresh():
  decision: UNRESOLVED
COLLISION soft  dep_bump       dep::pyproject.toml::httpx
  agent-deps-a   pyproject.toml:6  @@ -6 +6 @@ dependencies = [
  agent-deps-b   pyproject.toml:6  @@ -6 +6 @@ dependencies = [
  decision: UNRESOLVED
COLLISION soft  symbol_add     symbol::python::bump_guard
  agent-deps-a   src/app/deps_a.py:4  @@ -0,0 +1,5 @@
  agent-deps-b   src/app/deps_b.py:4  @@ -0,0 +1,6 @@
  decision: UNRESOLVED
4 collisions, 0 decided, 2 blocking
ledger: .premerge/ledger.yaml
```

Command reference:

| Command | Purpose |
| --- | --- |
| `premerge init` | write `.premerge/config.yaml` |
| `premerge claims --branch <rev>` | print one branch's claims as YAML or JSON |
| `premerge scan --branch a --branch b` | extract several branches and write the ledger |
| `premerge show <id>` | print one collision and both sides' locations |
| `premerge board` | record keep / merge / drop interactively or with `--decide` |
| `premerge gate` | exit non-zero while a hard collision is unresolved, a ref moved, or an in-scope branch was not scanned |
| `premerge report --format md` | render the paste-ready collision matrix |

v0.2 boundaries: extractors cover Python, JavaScript/TypeScript and Go; symbols are compared by normalized name with no type or cross-language resolution; decisions are only written to the ledger and never executed (no automatic revert, branch deletion or forced merge); the ledger works per repository, not across repositories or organizations. Hard severity is a fixed string rule, so precision depends on the key design — which is also why no model is involved and the tool runs on an intranet.

<h2><img src="./assets/icons/route.svg" width="22" height="22" alt=""> Division of responsibility</h2>

| Tool | Owns | Does not own |
| --- | --- | --- |
| `git merge` / PR conflict detection | whether text lines overlap | the same intent on different lines |
| Resource leases / worktree isolation | who holds a port, directory or lock | whether two agents did the same work |
| Per-agent plan dashboards | one agent's progress | duplication and forks across agents |
| Premerge | duplicates and forks of normalized keys, plus one explicit decision | semantic similarity, automatic code changes, a hosted service |

<h2><img src="./assets/icons/credit-card.svg" width="22" height="22" alt=""> Pricing</h2>

The core CLI is open source under MIT, and everything in the repository is free to use today: one repository, one process, read-only git, no hosted service, and no licensing or entitlement machinery.

A paid edition for teams is not available yet. Below is the intended shape (all prices are estimates, valid only in a written quote); nothing here is on sale or promised right now:

- **Two-week pilot** (planned): ¥8,000–15,000 for one repository (estimate). Would include adapting the fixture to your branch layout, two review workshops, one team policy pack (YAML) and a written collision report.
- **Annual team license** (planned): ¥400–800 per seat per year (estimate), 10-seat minimum. Would include policy packs and ledger audit export.
- **Delivery** (planned): delivered for use on your intranet, with corporate transfer and a Chinese VAT invoice (增值税专用发票) as the billing path. v0.2.0 has no hosted service, and this repository contains no licensing code.

Until a paid edition exists, the items above are a service scope to be agreed, not v0.2.0 features; the single way to talk about them is the call below.

It starts with a 45-minute call: you mirror one repository, we run `premerge scan --base main --branch <a> --branch <b>` live. If a hard collision appears, you can sign the two-week pilot against a purchase order once it becomes available; if none appears, that is the finding, and we say so. All prices are estimates and subject to a written quote.

<h2><img src="./assets/icons/route.svg" width="22" height="22" alt=""> Roadmap</h2>

- **v0.2.0 (current)**: `claims`, `scan`, `board`, `gate` and `report` all work; the ledger binds scanned commit SHAs and claim fingerprints, and `gate` fails closed on stale ledgers and unscanned branches; six-branch fixture; 81 tests; bilingual docs and a terminal recording.
- **Next (candidates, not commitments)**: Java / Rust extractors; a GitLab CI template; a GitHub App / GitLab bot that posts the `report` markdown to a pull request; hosted decision audit for teams; issue-tracker sync.
- **Not planned**: executing decisions (revert / branch deletion / forced merge), LLM-based semantic similarity, cross-repository ledgers.

<h2><img src="./assets/icons/file-text.svg" width="22" height="22" alt=""> License</h2>

MIT. See [LICENSE](./LICENSE).

<p align="center"><sub><a href="./LICENSE">MIT</a> © 2026 SuperMarioYL</sub></p>
